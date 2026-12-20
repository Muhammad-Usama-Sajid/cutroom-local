"""Vidu's rules engine (owner's Build Addendum r3 sections 12.4 and 12.5; order of work step 10, Phase A).

A rule is data: an id, a name, a plain description, a kind, a scope, a condition, an action or limit (its exact
form), a priority, its source (starter, suggestion or owner), a status (active or disabled), a version, dates and
usage statistics. Kinds:

    preference  a default value (a pause length, a caption style)              action {"setting": .., "value": ..}
    limit       something never to do ("never zoom on Arabic quotations")     action {"check": .., ...} or
                                                                              {"avoid_command": ..}
    procedure   something always to do ("add the outro to every long video")  action {"add_command": ..} or a check
    threshold   a measured boundary (the maximum caption reading speed)       action {"check": .., limits}

Where rules act: in planning (their plain words and exact form are context for the model), in the validator
(limits and thresholds are enforced step by step on a copy before anything is applied: a step that newly breaks
one goes back to the model), in the critic (the finished plan is checked against every active rule) and in the
trace (which rules shaped each decision). When rules disagree, PRECEDENCE decides: the content policy and safety,
then protected ranges (both always enforced, whatever any rule says), then the owner's approved rules, memory, the
Learn profile, the starter rules, and last the model's own choices; the Rules tab flags conflicts.

Every change keeps the previous version (history and rollback); a deleted rule can be restored; starter rules ship
in STARTER and behave exactly like learned ones (the owner can edit, switch off or delete them, and an edited
starter rule keeps the owner's values across updates). Stored in <data>/vidu/rules.json.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
import json
import math
import os
from pathlib import Path
import re
import threading
import time
import uuid

import craft_checks  # The "Craft" area's checks (task CRAFT); it imports nothing from here at import time.

FORMAT = 1
KINDS = ("preference", "limit", "procedure", "threshold")
SOURCES = ("starter", "suggestion", "owner")
STATUSES = ("active", "disabled")
SCOPE_TYPES = ("all", "goal", "recipe", "brand_kit", "channel")
AREAS = ("Captions", "Audio", "Cutting", "Shorts", "Religious content", "Visual", "Brand", "Craft", "Your rules")
# Section 12.4, strongest first. The first two are not rules: they are always enforced.
PRECEDENCE = ("the content policy and safety", "protected ranges", "your approved rules", "memory",
              "the Learn profile", "the starter rules", "the model's own choices")
LEVEL = {"owner": 2, "suggestion": 2, "starter": 5}  # Index into PRECEDENCE.
HONORIFICS = ("ﷺ", "صلی اللہ علیہ وسلم", "صلى الله عليه وسلم", "علیہ السلام", "عليه السلام", "رضی اللہ عنہ",
              "رضي الله عنه", "رضی اللہ عنہا", "رحمۃ اللہ علیہ", "رحمه الله", "(PBUH)", "PBUH", "(SAW)", "(SAWS)",
              "(AS)", "(RA)", "peace be upon him", "sallallahu alaihi wasallam", "alaihis salam", "radiallahu anhu")


class RuleError(ValueError):
    """A rule that cannot be stored or applied (shown to the owner like any refusal)."""


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class Rule:
    id: str
    name: str
    description: str
    kind: str
    area: str = "Your rules"
    scope: dict = field(default_factory=lambda: {"type": "all"})
    condition: dict = field(default_factory=dict)
    action: dict = field(default_factory=dict)
    priority: int = 50
    source: str = "owner"
    status: str = "active"
    version: int = 1
    created: str = ""
    updated: str = ""
    basis: str = ""
    stats: dict = field(default_factory=lambda: {"used": 0, "blocked": 0, "found": 0, "last": ""})

    @property
    def active(self) -> bool:
        return self.status == "active"

    @property
    def level(self) -> int:
        return LEVEL.get(self.source, 5)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Rule":
        values = {key: deepcopy(value) for key, value in data.items() if key in cls.__dataclass_fields__}
        return cls(**values)

    def exact(self) -> str:
        """The exact form shown beside the plain words (kind, scope, condition, action)."""
        form = {"kind": self.kind, "scope": self.scope, "action": self.action}
        if self.condition:
            form["condition"] = self.condition
        return json.dumps(form, ensure_ascii=False, sort_keys=True)

    def scope_text(self) -> str:
        kind, value = self.scope.get("type", "all"), self.scope.get("value", "")
        return {"all": "all videos", "goal": f"the Auto Edit goal '{value}'", "recipe": f"the recipe '{value}'",
                "brand_kit": f"the Brand Kit '{value}'", "channel": f"the channel '{value}'"}.get(kind, "all videos")

    def in_scope(self, *, goal: str = "", recipe: str = "", brand_kit: str = "", channel: str = "") -> bool:
        kind, value = self.scope.get("type", "all"), self.scope.get("value", "")
        return (kind == "all" or (kind == "goal" and value == goal) or (kind == "recipe" and value == recipe)
                or (kind == "brand_kit" and value == brand_kit) or (kind == "channel" and value == channel))


def _starter(rule_id, area, kind, name, description, action, basis, *, scope=None, condition=None, priority=40):
    return {"id": rule_id, "name": name, "description": description, "kind": kind, "area": area,
            "scope": scope or {"type": "all"}, "condition": condition or {}, "action": action, "priority": priority,
            "source": "starter", "basis": basis}


# Section 12.5: the starter rule library. Values are defaults the owner can change.
STARTER = [
    _starter("starter.captions.line_length", "Captions", "threshold", "Caption line length",
             "At most 42 characters per line and at most 2 lines per caption; keep text on one line unless it is "
             "longer than that.", {"check": "caption_lines", "max_chars": 42, "max_lines": 2},
             "Netflix Timed Text Style Guides (Latin script); for Urdu and Arabic the same start, tuned per font."),
    # One caption speed rule (the owner's question 57, 14 November 2026): the same "too fast" limits as the captions
    # Cutroom makes (subtitles.too_fast). A max_cps the owner sets here is used instead, for every script.
    _starter("starter.captions.reading_speed", "Captions", "threshold", "Caption reading speed",
             "Not faster than people can read: at most 20 characters a second in English, Urdu and Arabic (only the "
             "base letters count, not the harakat), 22 in Hindi.", {"check": "caption_reading_speed"},
             "Netflix's adult maximums (English 20, Hindi 22, Arabic 20; Urdu follows Arabic): "
             "docs/research/caption-reading-speed.md. Captions made by Cutroom use the same limits."),
    _starter("starter.captions.duration", "Captions", "threshold", "Caption duration",
             "Each caption shows for at least 0.7 seconds and at most 7 seconds.",
             {"check": "caption_duration", "min_ms": 700, "max_ms": 7000},
             "Plan v2 readability (section 6.5 row 9): 0.7 s is the least the eye needs to find a caption (Netflix "
             "says 5/6 s); common practice for the maximum. A too-short caption is lengthened into the gap after it."),
    _starter("starter.captions.shot_changes", "Captions", "threshold", "Captions and shot changes",
             "Caption changes follow shot changes; a caption ending at a cut ends two frames before it.",
             {"check": "caption_cut_gap", "frames": 2}, "Netflix timing requirements."),
    _starter("starter.captions.phrase_breaks", "Captions", "limit", "Line breaks keep names whole",
             "Break caption lines at natural phrase boundaries, never inside a name or an honorific.",
             {"check": "caption_breaks"}, "Common subtitling practice."),
    _starter("starter.audio.loudness", "Audio", "threshold", "Loudness for YouTube, TikTok and Instagram",
             "Integrated loudness -14 LUFS and a true peak no higher than -1 dBTP.",
             {"check": "loudness", "target_lufs": -14.0, "tolerance_lu": 1.0, "max_true_peak": -1.0},
             "A widely used platform target; louder uploads are turned down."),
    _starter("starter.audio.fades_ducking", "Audio", "procedure", "Fades at audio cuts, music under speech",
             "Short fades at every audio cut; music ducked under speech.",
             {"check": "audio_fades", "min_fade_ms": 10}, "Existing master plan behaviour."),
    _starter("starter.cutting.words", "Cutting", "limit", "Never cut inside a word",
             "Never cut inside a word; leave a short handle before and after speech.",
             {"check": "cut_inside_word", "handle_ms": 150, "setting": "cutting.handle_ms", "value": 150},
             "Existing master plan behaviour."),
    _starter("starter.cutting.linked", "Cutting", "limit", "Picture and sound stay together",
             "Keep linked picture and sound together (in sync) unless a J or L cut is intended.",
             {"check": "linked_in_sync"}, "Existing master plan behaviour."),
    _starter("starter.cutting.pauses", "Cutting", "preference", "Pauses worth cutting",
             "A pause is worth removing from about 0.7 seconds of silence.",
             {"setting": "cutting.pause_min_ms", "value": 700}, "Existing rules-based planner default."),
    _starter("starter.shorts.hook", "Shorts", "procedure", "The hook comes first",
             "The first 3 seconds carry the hook; a brand intro, if any, comes after the hook.",
             {"check": "shorts_hook", "hook_ms": 3000}, "Common short-form practice.",
             condition={"aspect": "vertical"}),
    _starter("starter.shorts.safe_zones", "Shorts", "limit", "Keep out of the platform buttons",
             "Keep text and graphics out of the platform's on-screen button areas (the bottom fifth and the right "
             "edge of a vertical video).", {"check": "safe_zones", "bottom": 0.20, "right": 0.12, "right_from": 0.30},
             "Existing pre-publish safe-zone check.", condition={"aspect": "vertical"}),
    _starter("starter.religious.verses", "Religious content", "limit", "Never cut mid-verse",
             "Never cut Quran recitation or Arabic quotations mid-verse (protected ranges stay whole).",
             {"check": "protected_cut"}, "Existing recitation protection; protected ranges come before every rule."),
    _starter("starter.religious.no_zoom", "Religious content", "limit", "No zoom on recitation",
             "No zoom or punch-in effects on recitation or Arabic quotations.", {"check": "protected_zoom"},
             "Owner preference (default)."),
    _starter("starter.religious.no_music", "Religious content", "limit", "No music under recitation",
             "No background music under Quran recitation.", {"check": "protected_music"},
             "Owner preference (default, changeable)."),
    _starter("starter.religious.honorifics", "Religious content", "limit", "Honorifics stay with names",
             "Keep honorifics (for example the salutation after the Prophet's name) attached to names in captions "
             "and lower thirds.", {"check": "honorifics", "honorifics": list(HONORIFICS)},
             "Owner preference (default)."),
    _starter("starter.visual.faces", "Visual", "limit", "Never cover a face",
             "Captions and graphics never cover a detected face.", {"check": "faces", "needs": "vision"},
             "Vision understanding (addendum section 2.2): faces found on sampled frames (Phase B)."),
    # Phase B, the critic's visual checks (docs/PHASE_B_VISION.md section 3). An owner's rules file gets these the
    # first time it is read after the update (RuleStore._data adds starter rules it does not hold yet).
    _starter("starter.vision.title_not_on_black", "Visual", "limit", "Titles do not sit on black",
             "A title is not shown over a black picture for more than half of its time; it starts with the first "
             "picture after the black.", {"check": "black_under_title", "max_black": 0.5, "needs": "vision"},
             "Vision understanding (addendum section 2.2): the picture under titles on sampled frames."),
    _starter("starter.vision.graphics_do_not_overlap", "Visual", "limit", "Graphics do not cover each other",
             "Two titles, captions or graphics shown at the same time do not cover each other (by more than a "
             "tenth of the smaller one).", {"check": "overlapping_graphics", "max_overlap": 0.10},
             "Common motion-graphics practice; checked on the boxes the critic sees."),
    _starter("starter.audio.music_under_speech", "Audio", "threshold", "Music stays under speech",
             "Where music and speech play together, the music stays at least 6 dB under the voice.",
             {"check": "music_over_speech", "min_db": 6.0},
             "Common mixing practice (dialogue first); measured on the files' sound with gains and ducking."),
    _starter("starter.cutting.quotes_whole", "Religious content", "limit", "Arabic quotations stay whole",
             "An Arabic quotation inside an Urdu or English talk is never cut in the middle (nor is a protected "
             "range).", {"check": "quote_cut", "handle_ms": 150},
             "Owner preference (default): quotations keep their meaning only when whole."),
    # Plan v2 B5 (section 6.4 row 2; the owner's decision R17): a Short keeps the speaker's meaning. These come
    # before the hook: a Short that grabs attention but says what the speaker did not mean is refused.
    _starter("starter.shorts.whole_sentences", "Shorts", "limit", "A Short ends on a whole sentence",
             "A Short never ends in the middle of a sentence: it ends where the speaker finishes one.",
             {"check": "short_ending", "gap_ms": 700}, "Owner's decision R17: faithful meaning first.",
             condition={"aspect": "vertical"}),
    _starter("starter.shorts.meaning", "Shorts", "limit", "Cuts keep the meaning",
             "A cut never removes a 'not', 'except', 'but' or 'unless' right before or after the words that are "
             "kept, so no sentence is taken out of its meaning.", {"check": "meaning_cut", "reach_ms": 1500},
             "Owner's decision R17: no Short that misrepresents the speaker.", condition={"aspect": "vertical"}),
    _starter("starter.shorts.citations", "Religious content", "limit", "Quotations keep their citation",
             "A Short that keeps a quotation or a Quran verse keeps who said it ('Allah says', 'the Prophet said'), "
             "and never keeps the citation without its quotation.", {"check": "citation_whole", "reach_ms": 5000},
             "Owner's decision R17: complete quotations and Quran citations first.",
             condition={"aspect": "vertical"}),
    _starter("starter.brand.kit", "Brand", "procedure", "Follow the Brand Kit",
             "Watermark, intro and outro follow the active Brand Kit.", {"check": "brand_kit"},
             "Brand Kit (addendum section 6)."),
    # Plan v2 B6 (section 6.5 row 9): readability. The caption rules above carry the reading speed (subtitles'
    # limits) and the 0.7 s minimum; these add the hold time of titles, the text size, the safe margins and the
    # contrast. Each finding says why; the fixes only lengthen into a gap, move inside, enlarge or add an outline.
    _starter("starter.readability.hold", "Visual", "threshold", "Titles hold long enough to read",
             "A title or lower third stays at least 1.5 seconds plus the time to read it at 17 characters a "
             "second.", {"check": "title_hold", "min_ms": 1500, "max_cps": 17.0},
             "Broadcast practice for lower thirds (about 1.5 s to notice a title, then reading time); a short "
             "title is lengthened into the gap after it."),
    _starter("starter.readability.text_size", "Visual", "threshold", "Text at least 28 px at 1080p",
             "Captions and titles use a font of at least 28 px at 1080p (scaled with the frame), so they read on "
             "a phone.", {"check": "text_size", "min_px": 28},
             "Platform caption guidance and phone viewing: smaller text is unreadable at a phone's size; the fix "
             "enlarges the font when the box can grow."),
    _starter("starter.readability.safe_margins", "Visual", "limit", "Text keeps the safe margins",
             "Captions and titles stay 5 % of the frame away from every edge (the title-safe margin).",
             {"check": "safe_margins", "margin": 0.05},
             "The broadcast title-safe area; TVs overscan and phones round their corners. The fix moves the text "
             "inside the margin."),
    _starter("starter.readability.contrast", "Visual", "threshold", "Text contrast 4.5:1",
             "Text keeps a contrast of at least 4.5:1 with its background box or outline (or with the picture's "
             "brightness when the critic measured it).", {"check": "text_contrast", "min_ratio": 4.5},
             "WCAG 2.2 AA (success criterion 1.4.3). Text without a box or outline gets an outline in black or "
             "white, whichever contrasts more."),
    # Plan v2 B6 (section 6.5 row 8): text burned into the footage (burned_text.py, no model).
    _starter("starter.vision.burned_text", "Visual", "limit", "Captions keep off text in the picture",
             "Captions and titles are not placed over text that is already in the footage (a sign, a slide, a "
             "broadcast's own lower third or captions).", {"check": "burned_text", "max_overlap": 0.10,
                                                           "needs": "vision"},
             "Words over words cannot be read. The text in the picture is found without a model (OpenCV edges and "
             "letter shapes); the fix moves the caption to the nearest clear place."),
    # Plan v2 B5 (section 6.4 row 12): no cut on a glance at the notes.
    _starter("starter.vision.look_away", "Cutting", "limit", "No cut on a look away",
             "In a talk, a cut does not start or end with the speaker looking away from the camera (down at the "
             "notes or to the side). The fix moves the cut 0.3 to 1 second to where the speaker looks at the "
             "camera, only through a pause: no word and no protected range is cut or added.",
             {"check": "look_away", "max_turn": 0.12, "nod_low": 0.2, "nod_high": 0.75, "handle_ms": 150,
              "needs": "vision"},
             "A cut on a glance away looks like a mistake. The face model's landmarks (eyes, nose, mouth) show "
             "where the head turns: the nose more than 12 % of the face's width off the middle of the eyes, or "
             "low towards the mouth (looking down); a face that was there a moment before and is gone at the cut "
             "counts too. The limits are first guesses, not measured on real talks yet."),
]
# Task CRAFT (research r11): does the edit look professional - pace, static stretches, dead air, clutter, fonts,
# the hook... All preferences (the validator never refuses a step for them; the critic counts what a plan made
# worse); advisory ones report only in the review (craft_checks.scorecard).
STARTER.extend(craft_checks.starter_rules())
STARTER_IDS = tuple(item["id"] for item in STARTER)
# What an update brings to a starter rule the owner never edited (RuleStore._data).
STARTER_FIELDS = ("name", "description", "kind", "area", "scope", "condition", "action", "priority", "basis")


# ----------------------------------------------------------------------------- validation
def validate_rule(rule: Rule) -> Rule:
    if not rule.name.strip() or len(rule.name) > 120:
        raise RuleError("A rule needs a name of at most 120 characters.")
    if len(rule.description) > 800:
        raise RuleError("A rule's description holds at most 800 characters.")
    if rule.kind not in KINDS:
        raise RuleError(f"A rule is a preference, a limit, a procedure or a threshold, not '{rule.kind}'.")
    if rule.source not in SOURCES or rule.status not in STATUSES:
        raise RuleError("A rule's source is starter, suggestion or owner; its status active or disabled.")
    if not isinstance(rule.scope, dict) or rule.scope.get("type", "all") not in SCOPE_TYPES:
        raise RuleError("A rule applies to all videos, one goal, one recipe, one Brand Kit or one channel.")
    if rule.scope.get("type", "all") != "all" and not str(rule.scope.get("value", "")).strip():
        raise RuleError("Name the goal, recipe, Brand Kit or channel the rule applies to.")
    if not isinstance(rule.action, dict) or not isinstance(rule.condition, dict):
        raise RuleError("A rule's action and condition are objects.")
    check = rule.action.get("check")
    if check is not None and check not in CHECKS:
        raise RuleError(f"Unknown check '{check}'.")
    for key, value in rule.action.items():
        if key.startswith(("max_", "min_")) or key in ("frames", "handle_ms", "hook_ms", "gap_ms", "reach_ms"):
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                raise RuleError(f"'{key}' must be a number.")
            if key != "max_true_peak" and value < 0:
                raise RuleError(f"'{key}' cannot be negative.")
    if not isinstance(rule.priority, int) or not 0 <= rule.priority <= 100:
        raise RuleError("A rule's priority is a whole number from 0 to 100.")
    return rule


# ----------------------------------------------------------------------------- the store
class RuleStore:
    """<data>/vidu/rules.json: {"format", "rules": [...], "history": {id: [older versions]}, "deleted": {id: rule},
    "decisions": {...}}. Starter rules missing from the file (new in an update) are added; edited ones keep the
    owner's values; deleted starter rules stay deleted until restored."""

    def __init__(self, folder: Path | str):
        self.folder = Path(folder)
        self.path = self.folder / "rules.json"
        self._lock = threading.RLock()

    def _read(self) -> dict:
        # A damaged file is moved aside and the last good backup restored, never read as empty and saved over
        # (safe_json_store; architecture audit 11 P-M1).
        import safe_json_store
        return safe_json_store.read_store(
            self.path, lambda data: isinstance(data, dict) and data.get("format") == FORMAT,
            lambda: {"format": FORMAT, "rules": [], "history": {}, "deleted": {}})

    def _write(self, data: dict) -> None:
        import safe_json_store
        safe_json_store.write_store(self.path, data)  # Atomic, with rolling .bak1-.bak3 copies.

    def _data(self) -> dict:
        """The file with today's starter rules added, and a starter rule the owner never edited (version 1) brought
        to today's words and values (written back when something changed); an edited one keeps the owner's values."""
        data = self._read()
        present = {item.get("id") for item in data["rules"]} | set(data.get("deleted", {}))
        added = False
        current = {item["id"]: item for item in STARTER}
        for stored in data["rules"]:
            fresh = current.get(stored.get("id"))
            if fresh is None or stored.get("source") != "starter" or int(stored.get("version", 1) or 1) > 1:
                continue
            for key in STARTER_FIELDS:
                if stored.get(key) != fresh[key]:
                    stored[key] = deepcopy(fresh[key])
                    added = True
        for item in STARTER:
            if item["id"] not in present:
                stamp = _now()
                data["rules"].append(Rule.from_dict({**deepcopy(item), "created": stamp, "updated": stamp}).to_dict())
                added = True
        if added:
            self._write(data)
        return data

    def rules(self) -> list[Rule]:
        with self._lock:
            return [Rule.from_dict(item) for item in self._data()["rules"]]

    def get(self, rule_id: str) -> Rule:
        for rule in self.rules():
            if rule.id == rule_id:
                return rule
        raise RuleError(f"There is no rule '{rule_id}'.")

    def _replace(self, data: dict, rule: Rule, *, keep_previous: bool = True) -> None:
        for index, item in enumerate(data["rules"]):
            if item.get("id") == rule.id:
                if keep_previous:
                    data.setdefault("history", {}).setdefault(rule.id, []).append(item)
                data["rules"][index] = rule.to_dict()
                return
        data["rules"].append(rule.to_dict())

    def create(self, rule: Rule | dict) -> Rule:
        with self._lock:
            rule = Rule.from_dict(rule if isinstance(rule, dict) else rule.to_dict())
            if not rule.id or rule.id.startswith("starter.") or rule.source == "starter":
                rule.id = f"rule-{uuid.uuid4().hex[:10]}"
            if rule.source == "starter":
                rule.source = "owner"
            stamp = _now()
            rule.created = rule.updated = stamp
            rule.version = 1
            rule.stats = {"used": 0, "blocked": 0, "found": 0, "last": ""}
            validate_rule(rule)
            data = self._data()
            if any(item.get("id") == rule.id for item in data["rules"]):
                raise RuleError(f"A rule '{rule.id}' already exists.")
            data["rules"].append(rule.to_dict())
            self._write(data)
            return rule

    def update(self, rule_id: str, changes: dict) -> Rule:
        """Change a rule's name, description, kind, area, scope, condition, action, priority or status; the
        previous version is kept in its history."""
        allowed = {"name", "description", "kind", "area", "scope", "condition", "action", "priority", "status"}
        unknown = sorted(set(changes) - allowed)
        if unknown:
            raise RuleError(f"A rule's {', '.join(unknown)} cannot be changed.")
        with self._lock:
            data = self._data()
            current = next((Rule.from_dict(item) for item in data["rules"] if item.get("id") == rule_id), None)
            if current is None:
                raise RuleError(f"There is no rule '{rule_id}'.")
            updated = Rule.from_dict({**current.to_dict(), **deepcopy(changes)})
            if updated.to_dict() == current.to_dict():
                return current
            updated.version = current.version + 1
            updated.updated = _now()
            validate_rule(updated)
            self._replace(data, updated)
            self._write(data)
            return updated

    def set_status(self, rule_id: str, status: str) -> Rule:
        return self.update(rule_id, {"status": status})

    def delete(self, rule_id: str) -> Rule:
        with self._lock:
            data = self._data()
            rule = next((item for item in data["rules"] if item.get("id") == rule_id), None)
            if rule is None:
                raise RuleError(f"There is no rule '{rule_id}'.")
            data["rules"] = [item for item in data["rules"] if item.get("id") != rule_id]
            data.setdefault("deleted", {})[rule_id] = {**rule, "deleted": _now()}
            self._write(data)
            return Rule.from_dict(rule)

    def deleted(self) -> list[Rule]:
        return [Rule.from_dict(item) for item in self._read().get("deleted", {}).values()]

    def restore(self, rule_id: str) -> Rule:
        with self._lock:
            data = self._data()
            item = data.get("deleted", {}).pop(rule_id, None)
            if item is None:
                raise RuleError(f"There is no deleted rule '{rule_id}'.")
            rule = Rule.from_dict(item)
            rule.updated = _now()
            data["rules"].append(rule.to_dict())
            self._write(data)
            return rule

    def history(self, rule_id: str) -> list[Rule]:
        """Older versions, oldest first."""
        return [Rule.from_dict(item) for item in self._read().get("history", {}).get(rule_id, [])]

    def rollback(self, rule_id: str, version: int) -> Rule:
        """Bring back an older version's content as the newest version (the history keeps everything)."""
        older = next((rule for rule in self.history(rule_id) if rule.version == version), None)
        if older is None:
            raise RuleError(f"Rule '{rule_id}' has no version {version}.")
        return self.update(rule_id, {key: getattr(older, key) for key in
                                     ("name", "description", "kind", "area", "scope", "condition", "action",
                                      "priority", "status")})

    def record_use(self, uses: dict) -> None:
        """{rule id: {"used": n, "blocked": n, "found": n}} after a run (usage statistics, not new versions)."""
        if not uses:
            return
        with self._lock:
            data = self._data()
            stamp = _now()
            for item in data["rules"]:
                counts = uses.get(item.get("id"))
                if not counts:
                    continue
                stats = item.setdefault("stats", {"used": 0, "blocked": 0, "found": 0, "last": ""})
                for key in ("used", "blocked", "found"):
                    stats[key] = int(stats.get(key, 0)) + int(counts.get(key, 0))
                stats["last"] = stamp
            self._write(data)

    # ----- precedence and conflicts
    def conflicts(self, rules: list[Rule] | None = None) -> list[tuple[Rule, Rule, str]]:
        return conflicts(rules if rules is not None else self.rules())

    def effective(self, *, goal: str = "", recipe: str = "", brand_kit: str = "", channel: str = "",
                  aspect: str = "") -> list[Rule]:
        return effective(self.rules(), goal=goal, recipe=recipe, brand_kit=brand_kit, channel=channel, aspect=aspect)


def _target(rule: Rule):
    action = rule.action
    if "setting" in action:
        return ("setting", action["setting"])
    if "check" in action:
        return ("check", action["check"])
    for key in ("avoid_command", "add_command"):
        if key in action:
            return ("command", action[key])
    return None


def _scopes_overlap(a: Rule, b: Rule) -> bool:
    first, second = a.scope.get("type", "all"), b.scope.get("type", "all")
    return first == "all" or second == "all" or (first == second and a.scope.get("value") == b.scope.get("value"))


def _parameters(rule: Rule) -> dict:
    return {key: value for key, value in rule.action.items() if key not in ("check", "setting", "needs")}


def conflicts(rules: list[Rule]) -> list[tuple[Rule, Rule, str]]:
    """Pairs of active rules that disagree (same setting or check with other values, or one avoids the command the
    other adds), with the reason; the first of each pair wins (precedence, then priority, then the newer)."""
    found = []
    active = [rule for rule in rules if rule.active and _target(rule) is not None]
    for index, first in enumerate(active):
        for second in active[index + 1:]:
            if _target(first) != _target(second) or not _scopes_overlap(first, second):
                continue
            target = _target(first)
            if target[0] == "command":
                disagree = ("avoid_command" in first.action) != ("avoid_command" in second.action)
                reason = f"one avoids '{target[1]}', the other adds it"
            else:
                disagree = _parameters(first) != _parameters(second)
                reason = f"both set '{target[1]}' to different values"
            if disagree:
                winner, loser = sorted((first, second), key=_strength)
                found.append((winner, loser, reason))
    return found


def _strength(rule: Rule):
    return (rule.level, -rule.priority, tuple(-ord(c) for c in rule.updated))


def effective(rules: list[Rule], *, goal: str = "", recipe: str = "", brand_kit: str = "", channel: str = "",
              aspect: str = "") -> list[Rule]:
    """The active rules in scope for a run, conflicts resolved (the losing rule of each conflict is left out)."""
    chosen = [rule for rule in rules if rule.active and rule.in_scope(goal=goal, recipe=recipe, brand_kit=brand_kit,
                                                                     channel=channel)
              and (not rule.condition.get("aspect") or not aspect or rule.condition["aspect"] == aspect)]
    losers = {loser.id for _winner, loser, _reason in conflicts(chosen)}
    return sorted((rule for rule in chosen if rule.id not in losers), key=_strength)


def setting(rules: list[Rule], name: str, default):
    """The value of a preference setting under the effective rules (the strongest rule that sets it)."""
    for rule in sorted(rules, key=_strength):
        if rule.active and rule.action.get("setting") == name and "value" in rule.action:
            return rule.action["value"], rule
    return default, None


def prompt_text(rules: list[Rule], *, compact: bool = False) -> str:
    """What the model is told: each rule's plain words and exact values (in precedence order). ``compact`` (a model
    on this PC, auto_plan.compact_for) leaves out each rule's name - its description says the same - and repeats a
    rule whose words are the same as an earlier one's only once."""
    lines, seen = [], set()
    for rule in rules:
        if not rule.active or rule.action.get("needs"):
            continue
        values = _parameters(rule)
        values.pop("honorifics", None)
        exact = f" ({', '.join(f'{key}={value}' for key, value in sorted(values.items()))})" if values else ""
        if compact:
            words = " ".join(f"{rule.description}{exact}".casefold().split())
            if words in seen:
                continue
            seen.add(words)
            lines.append(f"- [{rule.id}] {rule.description}{exact}")
            continue
        lines.append(f"- [{rule.id}] {rule.name}: {rule.description}{exact}")
    if not lines:
        return ""
    return ("Rules (the editor's approved rules first, then Cutroom's starter rules; Cutroom checks every step "
            "against the limits and thresholds and sends back what breaks them):\n" + "\n".join(lines))


# ----------------------------------------------------------------------------- checks (validator and critic)
@dataclass(frozen=True)
class Finding:
    rule_id: str
    key: str          # Identifies the problem across checks (a step that newly causes a key broke the rule).
    text: str
    at_ms: int = 0
    kind: str = "limit"
    end_ms: int = 0   # The end of the time range the finding is about (0: only at_ms; the Shorts checks name both).
    # The craft checks (craft_checks.py) also say what they measured, the target, the fix steps built from existing
    # commands ({cmd, args, reason}) and "soft" / "advisory"; outside equality and hashing, so findings compare as
    # before.
    measured: float | None = field(default=None, compare=False)
    target: str = field(default="", compare=False)
    fix: tuple = field(default=(), compare=False)
    severity: str = field(default="", compare=False)


def _frame_ms(project) -> float:
    try:
        return 1000.0 / float(project.frame_rate)
    except (TypeError, ValueError, ZeroDivisionError):
        return 1000.0 / 30


def _vertical(project) -> bool:
    return project.height > project.width


def _sources(project) -> dict:
    return {source.id: source for source in project.sources}


def _tracks(project) -> dict:
    return {track.id: track for track in project.tracks}


def _text_clips(project, *, captions_only: bool = False):
    """(clip, graphic, role) of every visible text graphic: caption, lower_third or title."""
    from brand_kit import graphic_role
    sources, tracks = _sources(project), _tracks(project)
    for clip in project.clips:
        source = sources.get(clip.source_id)
        graphic = getattr(source, "graphic", None)
        if clip.is_group or not getattr(clip, "enabled", True) or graphic is None or graphic.kind != "text":
            continue
        track = tracks.get(clip.track_id)
        role = graphic_role(track.name if track else "", getattr(clip, "label", "") or source.name)
        if captions_only and role != "caption":
            continue
        yield clip, graphic, role


def _text_runs(project) -> list[tuple[list, str]]:
    """([(clip, graphic)], role) of every visible text as the viewer reads it: pieces with the same words that touch
    on one track (a ripple cut or a split through a title) are one showing - a 5 s title cut in its middle is still
    on screen for 4 s without a break, not a 1 s title and a 3 s one. The hold rule judges the showing."""
    runs: list[tuple[list, str]] = []
    for clip, graphic, role in sorted(_text_clips(project), key=lambda item: (item[0].track_id, item[0].start_ms)):
        last, last_graphic = runs[-1][0][-1] if runs else (None, None)
        if (last is not None and last.track_id == clip.track_id and abs(clip.start_ms - last.end_ms) <= 1
                and last_graphic.text == graphic.text):
            runs[-1][0].append((clip, graphic))
        else:
            runs.append(([(clip, graphic)], role))
    return runs


def _text_looks(project) -> list[tuple[list, object, str]]:
    """([clips], graphic, role): each showing (_text_runs) split where its look changes - the pieces of a cut title
    that still share one graphic are judged once by the size, margin and contrast rules (a cut does not double a
    problem), a piece that was moved on its own is judged on its own."""
    looks: list[tuple[list, object, str]] = []
    for pieces, role in _text_runs(project):
        for index, (clip, graphic) in enumerate(pieces):
            if index and (looks[-1][1] is graphic or looks[-1][1] == graphic):
                looks[-1][0].append(clip)
            else:
                looks.append(([clip], graphic, role))
    return looks


def _layer_track(track) -> bool:
    """A track of layers over the picture, never a cut of it: motion graphics renders (engine.render_layer's
    transparent video) and the speaker's cut-out above a piece or words (text_behind: a silent copy of his clip;
    17 Nov 2026 - its edges were taken for cuts and every piece behind him was refused)."""
    from engines import TRACK_NAME as MOTION
    from text_behind import TRACK_NAME as CUTOUT
    return track is not None and (track.name.startswith(MOTION) or track.name.startswith(CUTOUT))


MIX_LEAST_MS = 80   # A clip that comes in or goes out over at least this long (a mix, a dip, a wipe) has a soft edge.


def _ramp_in_ms(clip) -> int:
    """How long the clip takes to come in at its start (0: a hard cut): a Fade in, a transform's opacity (a cross
    dissolve, a dip), an xfade transition (dip to white and the other drawn mixes) or a mask wipe that starts at
    its first moment."""
    first = int(getattr(clip, "effect_offset_ms", 0) or 0)
    longest = 0
    for effect in getattr(clip, "effects", None) or ():
        if not getattr(effect, "enabled", True):
            continue
        if effect.kind == "fade":
            longest = max(longest, int(effect.params.get("in_ms", 0) or 0))
        elif effect.kind == "xfade" and abs(int(effect.params.get("start_ms", -1) or 0) - first) <= 1:
            longest = max(longest, int(effect.params.get("duration_ms", 0) or 0))
        elif effect.kind in ("transform", "mask"):
            keys = (effect.keyframes or {}).get("opacity" if effect.kind == "transform" else "w") or []
            if len(keys) >= 2 and abs(int(keys[0].time_ms) - first) <= 1 and float(keys[0].value) <= 0.05:
                longest = max(longest, int(keys[-1].time_ms) - first)
    return longest


def _ramp_out_ms(clip) -> int:
    """How long the clip takes to go out at its end (0: a hard cut): a Fade out, or a transform's opacity going to
    nothing at its last moment (a dip to black)."""
    last = int(getattr(clip, "effect_offset_ms", 0) or 0) + int(clip.duration_ms)
    longest = 0
    for effect in getattr(clip, "effects", None) or ():
        if not getattr(effect, "enabled", True):
            continue
        if effect.kind == "fade":
            longest = max(longest, int(effect.params.get("out_ms", 0) or 0))
        elif effect.kind == "transform":
            keys = (effect.keyframes or {}).get("opacity") or []
            if len(keys) >= 2 and abs(int(keys[-1].time_ms) - last) <= 1 and float(keys[-1].value) <= 0.05:
                longest = max(longest, last - int(keys[0].time_ms))
    return longest


def _cuts(project) -> list[int]:
    """Edit points of the picture: where a video or picture clip starts or ends inside the sequence (graphics and
    captions are not shots, nor a layer over the picture - _layer_track). A soft edge is no shot change: a clip
    that comes in or goes out over MIX_LEAST_MS or more (a cross dissolve, a dip, a fade), and the end of a clip
    under a mix (a clip on a higher track still coming in over it there). The rule's purpose: a caption that changes
    a frame or two away from a HARD cut flickers; a mix changes the picture gradually over its length (20 Nov 2026:
    a 200 ms dissolve's edges, 100 ms either side of the old cut, refused IMG_7232's mixes)."""
    sources, tracks = _sources(project), _tracks(project)
    end = project.duration_ms
    order = {track.id: index for index, track in enumerate(project.tracks)}
    pictures = [clip for clip in project.clips
                if not (clip.is_group or sources.get(clip.source_id) is None or tracks.get(clip.track_id) is None
                        or tracks[clip.track_id].kind != "Video" or _layer_track(tracks[clip.track_id])
                        or sources[clip.source_id].media_type not in ("Video", "Image")
                        or not getattr(clip, "enabled", True))]
    coming = [(clip, ramp) for clip in pictures if (ramp := _ramp_in_ms(clip)) >= MIX_LEAST_MS]
    points = set()
    for clip in pictures:
        if clip.start_ms > 0 and _ramp_in_ms(clip) < MIX_LEAST_MS:
            points.add(clip.start_ms)
        if clip.end_ms < end and _ramp_out_ms(clip) < MIX_LEAST_MS and not any(
                order.get(other.track_id, -1) > order.get(clip.track_id, -1)
                and other.start_ms < clip.end_ms <= other.start_ms + ramp + 1 for other, ramp in coming):
            points.add(clip.end_ms)
    return sorted(points)


def _protected_spans(project):
    """(timeline start, timeline end, clip) where a clip shows a protected source range (recitation, quotations)."""
    sources = _sources(project)
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if clip.is_group or source is None or not getattr(clip, "enabled", True):
            continue
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        clip_out = clip.in_ms + clip.duration_ms * speed
        for start, end in getattr(source, "protected_ranges", []) or []:
            a, b = max(start, clip.in_ms), min(end, clip_out)
            if b > a:
                yield (clip.start_ms + round((a - clip.in_ms) / speed), clip.start_ms + round((b - clip.in_ms) / speed),
                       clip)


def _check_caption_lines(project, rule, ctx):
    max_chars, max_lines = int(rule.action.get("max_chars", 42)), int(rule.action.get("max_lines", 2))
    for clip, graphic, _role in _text_clips(project, captions_only=True):
        lines = [line.strip() for line in graphic.text.split("\n") if line.strip()]
        total = sum(len(line) for line in lines) + max(0, len(lines) - 1)
        if len(lines) > max_lines or total > max_chars * max_lines:
            yield Finding(rule.id, f"lines:{clip.id}", f"The caption at {_clock(clip.start_ms)} needs more than "
                          f"{max_lines} lines of {max_chars} characters.", clip.start_ms, rule.kind)
        elif any(len(line) > max_chars for line in lines) and len(lines) > 1:
            yield Finding(rule.id, f"line:{clip.id}", f"A line of the caption at {_clock(clip.start_ms)} is longer "
                          f"than {max_chars} characters.", clip.start_ms, rule.kind)


def reading_limit(rule) -> float | None:
    """The owner's own characters-a-second limit of a caption reading-speed rule, or None when the rule follows
    Cutroom's one caption speed rule (subtitles.too_fast: each script's own limit, base letters only in Arabic
    script). A starter rule the owner never edited (version 1) follows it even when it still holds the old 17."""
    value = (rule.action or {}).get("max_cps")
    if value is None or (rule.source == "starter" and rule.version <= 1):
        return None
    return float(value)


def caption_speed(text: str, duration_ms, rule) -> tuple[bool, float, float]:
    """(too fast, the caption's reading characters a second, the limit) under a reading-speed rule (reading_limit;
    the characters are counted as subtitles counts them)."""
    import subtitles
    cps = subtitles.reading_cps(text, duration_ms)
    limit = reading_limit(rule)
    if limit is None:
        return subtitles.too_fast(text, duration_ms), cps, subtitles.TOO_FAST_CPS[subtitles.caption_script(text)]
    return cps > limit + 0.05, cps, limit


def caption_reading_ms(text: str, rule, *, least: bool = False) -> int:
    """How long a caption must show under a reading-speed rule: the comfortable reading time (subtitles.reading_ms)
    or, ``least``, just under the "too fast" limit; the owner's own limit when he set one."""
    import subtitles
    limit = reading_limit(rule)
    if limit is not None:
        return reading_ms(text, limit)
    if not least:
        return subtitles.reading_ms(text)
    return int(math.ceil(subtitles.reading_characters(text) * 1000 / subtitles.TOO_FAST_CPS[
        subtitles.caption_script(text)]))


def _check_reading_speed(project, rule, ctx):
    for clip, graphic, _role in _text_clips(project, captions_only=True):
        if clip.duration_ms <= 0:
            continue
        fast, cps, limit = caption_speed(graphic.text, clip.duration_ms, rule)
        if fast:
            yield Finding(rule.id, f"cps:{clip.id}", f"The caption at {_clock(clip.start_ms)} needs "
                          f"{cps:.0f} characters per second (at most {limit:g}).", clip.start_ms, rule.kind)


def _check_caption_duration(project, rule, ctx):
    shortest, longest = int(rule.action.get("min_ms", 833)), int(rule.action.get("max_ms", 7000))
    for clip, _graphic, _role in _text_clips(project, captions_only=True):
        if clip.duration_ms < shortest - 1:
            yield Finding(rule.id, f"short:{clip.id}", f"The caption at {_clock(clip.start_ms)} shows for only "
                          f"{clip.duration_ms / 1000:.2f} s (at least {shortest / 1000:.2f} s).", clip.start_ms, rule.kind)
        elif clip.duration_ms > longest + 1:
            yield Finding(rule.id, f"long:{clip.id}", f"The caption at {_clock(clip.start_ms)} shows for "
                          f"{clip.duration_ms / 1000:.1f} s (at most {longest / 1000:g} s).", clip.start_ms, rule.kind)


def _check_caption_cut_gap(project, rule, ctx):
    frame = _frame_ms(project)
    gap = float(rule.action.get("frames", 2)) * frame
    cuts = _cuts(project)
    if not cuts:
        return
    import bisect
    for clip, _graphic, _role in _text_clips(project, captions_only=True):
        end = clip.end_ms
        for cut in cuts[bisect.bisect_left(cuts, end - 6 * frame):]:
            if cut > end + gap + frame:
                break
            if cut - gap - frame / 2 <= end <= cut - gap + frame / 2:
                continue  # Already the gap before this cut.
            if cut - gap < end <= cut + 6 * frame:
                # "Ends at the cut": closer than the gap before it, or a few frames after it.
                yield Finding(rule.id, f"gap:{clip.id}:{cut}", f"The caption ending at {_clock(end)} should end "
                              f"{rule.action.get('frames', 2)} frames before the cut at {_clock(cut)}.", end, rule.kind)
                break


def _words_of(text: str) -> list[str]:
    return [word.strip(".,!?;:'\"()[]«»،؛؟") for word in text.split()]


def _names(ctx) -> list[list[str]]:
    return [name.split() for name in (ctx or {}).get("names", []) if len(name.split()) > 1]


def _check_caption_breaks(project, rule, ctx):
    names = [[word.casefold() for word in name] for name in _names(ctx)]
    if not names:
        return
    clips = sorted(_text_clips(project, captions_only=True), key=lambda item: (item[0].track_id, item[0].start_ms))
    previous = None
    for clip, graphic, _role in clips:
        lines = [_words_of(line) for line in graphic.text.split("\n") if line.strip()]
        pieces = list(zip(lines, lines[1:]))
        if previous is not None and previous[0].track_id == clip.track_id and clip.start_ms - previous[0].end_ms < 200:
            pieces.append((previous[1], lines[0] if lines else []))
        for before, after in pieces:
            tail = [word.casefold() for word in before[-3:]]
            head = [word.casefold() for word in after[:3]]
            for name in names:
                for split in range(1, len(name)):
                    if tail[-split:] == name[:split] and head[:len(name) - split] == name[split:]:
                        yield Finding(rule.id, f"break:{clip.id}:{' '.join(name)}", f"The name '{' '.join(name)}' "
                                      f"is broken across lines or captions at {_clock(clip.start_ms)}.",
                                      clip.start_ms, rule.kind)
        previous = (clip, lines[-1] if lines else [])


def _check_honorifics(project, rule, ctx):
    honorifics = [item.casefold() for item in rule.action.get("honorifics", HONORIFICS) if item.strip()]
    texts = sorted(_text_clips(project), key=lambda item: (item[0].track_id, item[0].start_ms))
    previous = None
    for clip, graphic, role in texts:
        lines = [line.strip() for line in graphic.text.split("\n") if line.strip()]
        starts = lines[1:]
        if role == "caption" and previous is not None and previous.track_id == clip.track_id \
                and clip.start_ms - previous.end_ms < 200 and lines:
            starts = [lines[0]] + starts
        for line in starts:
            folded = line.casefold()
            if any(folded.startswith(honorific) for honorific in honorifics):
                yield Finding(rule.id, f"honorific:{clip.id}:{folded[:20]}", f"An honorific starts a new line or "
                              f"caption at {_clock(clip.start_ms)}: keep it with the name before it.", clip.start_ms,
                              rule.kind)
                break
        previous = clip if role == "caption" else previous


# The owner's question 202 (default, 20 Nov 2026): a RETAKE cut only - the earlier saying of words he says again at
# once - may go at the quietest point of a measured dip between two words (transcription.quiet_dips: 40 ms or more,
# 15 dB under the speech) when the words touch; every other cut keeps the handle. The compiler names each such cut
# point here (source media path -> its ms) as it plans it; the cut rule lets exactly those points pass.
RETAKE_CUTS: dict = {}
RETAKE_CUT_SLACK_MS = 15


def allow_retake_cut(path, source_ms: int) -> None:
    """Let the cut rule pass a retake cut at ``source_ms`` of the media ``path`` (a measured dip; question 202)."""
    RETAKE_CUTS.setdefault(str(path), set()).add(int(source_ms))


def _retake_cut(path, source_ms: int) -> bool:
    return any(abs(int(source_ms) - point) <= RETAKE_CUT_SLACK_MS for point in RETAKE_CUTS.get(str(path), ()))


def _check_cut_inside_word(project, rule, ctx):
    """Clip edges inside the source (cut points) never fall inside a word, and leave ``handle_ms`` between the cut
    and the speech that is kept (the last word before an out-point, the first word after an in-point) - except a
    retake cut at a measured dip (RETAKE_CUTS, question 202)."""
    import bisect
    handle = int(rule.action.get("handle_ms", 150))
    sources = _sources(project)
    ordered_words: dict[str, tuple[list, list]] = {}
    tracks = _tracks(project)
    for clip in project.clips:
        source = sources.get(clip.source_id)
        words = getattr(source, "transcript_words", None) if source is not None else None
        if (clip.is_group or not words or not getattr(clip, "enabled", True)
                or _layer_track(tracks.get(clip.track_id))):
            continue
        if source.id not in ordered_words:
            ordered = sorted((int(item[0]), int(item[1]), str(item[2])) for item in words if len(item) >= 3)
            ordered_words[source.id] = ([item[0] for item in ordered], ordered)
        starts, ordered = ordered_words[source.id]
        if not ordered:
            continue
        for side, edge in _edges(project, clip, source):  # A split clip's seamless join is not a cut.
            if _retake_cut(source.path, edge):
                continue
            at = _on_timeline(clip, edge)
            index = bisect.bisect_right(starts, edge) - 1  # The last word starting at or before the edge.
            current = ordered[index] if index >= 0 else None
            if current is not None and current[0] + 20 < edge < current[1] - 20:
                yield Finding(rule.id, f"word:{clip.id}:{side}:{current[0]}", f"A cut at {_clock(at)} falls inside "
                              f"the word '{current[2].strip()}'.", at, "limit")
                continue
            if side == "out":  # The kept speech ends before the out-point.
                kept = next((ordered[i] for i in range(index, max(-1, index - 3), -1) if ordered[i][1] <= edge), None)
                gap = edge - kept[1] if kept else None
            else:  # The kept speech starts after the in-point.
                kept = next((ordered[i] for i in range(max(0, index), min(len(ordered), index + 3))
                             if ordered[i][0] >= edge), None)
                gap = kept[0] - edge if kept else None
            if gap is not None and 0 <= gap < handle - 20:
                yield Finding(rule.id, f"handle:{clip.id}:{side}:{kept[0]}", f"A cut at {_clock(at)} leaves only "
                              f"{gap} ms beside the word '{kept[2].strip()}' (at least {handle} ms).", at, "threshold")


def _on_timeline(clip, source_ms: int) -> int:
    speed = float(getattr(clip, "speed", 1.0) or 1.0)
    return clip.start_ms + round((source_ms - clip.in_ms) / speed)


def _check_linked_in_sync(project, rule, ctx):
    frame = _frame_ms(project)
    sources, tracks = _sources(project), _tracks(project)
    sounds = [clip for clip in project.clips if not clip.is_group and tracks.get(clip.track_id) is not None
              and tracks[clip.track_id].kind == "Audio"]
    for clip in project.clips:
        track = tracks.get(clip.track_id)
        source = sources.get(clip.source_id)
        if clip.is_group or track is None or track.kind != "Video" or source is None or not source.has_audio \
                or getattr(clip, "sound", True):
            continue
        speed = float(getattr(clip, "speed", 1.0) or 1.0)
        for sound in sounds:
            if sound.source_id != clip.source_id or sound.start_ms >= clip.end_ms or sound.end_ms <= clip.start_ms:
                continue
            offset = (clip.start_ms - clip.in_ms / speed) - (sound.start_ms - sound.in_ms / speed)
            if abs(offset) > frame / 2:
                yield Finding(rule.id, f"sync:{clip.id}:{sound.id}", f"The picture at {_clock(clip.start_ms)} and "
                              f"its separated sound are {abs(offset):.0f} ms out of sync.", clip.start_ms, rule.kind)


def _check_shorts_hook(project, rule, ctx):
    if not _vertical(project):
        return
    hook = int(rule.action.get("hook_ms", 3000))
    kit = (ctx or {}).get("brand_kit") or {}
    intros = {str(path).casefold() for path in _kit_paths(kit, "intro")}
    if not intros:
        return
    sources = _sources(project)
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if source is not None and str(source.path).casefold() in intros and clip.start_ms < hook:
            yield Finding(rule.id, f"hook:{clip.id}", f"The brand intro starts at {_clock(clip.start_ms)}: in a Short "
                          f"the first {hook / 1000:g} seconds carry the hook, the intro comes after it.", clip.start_ms,
                          rule.kind)


def _check_safe_zones(project, rule, ctx):
    if not _vertical(project):
        return
    width, height = project.width, project.height
    bottom = height * (1 - float(rule.action.get("bottom", 0.20)))
    right = width * (1 - float(rule.action.get("right", 0.12)))
    right_from = height * float(rule.action.get("right_from", 0.30))
    for clip, graphic, role in _text_clips(project):
        x, y = float(graphic.x), float(graphic.y)
        w, h = float(graphic.width), float(graphic.height)
        if y + h > bottom + 1 or (x + w > right + 1 and y + h > right_from):
            yield Finding(rule.id, f"zone:{clip.id}", f"The {role.replace('_', ' ')} at {_clock(clip.start_ms)} reaches "
                          "into the platform's button area (bottom or right edge).", clip.start_ms, rule.kind)


def _check_protected_cut(project, rule, ctx):
    """A protected range shown before must stay whole (the validator also enforces it regardless of rules). For a
    goal that makes a new sequence (ctx["derived"]) it may also be left out completely."""
    before = (ctx or {}).get("before")
    if before is None:
        return
    for problem in protected_problems(before, project, derived=bool((ctx or {}).get("derived"))):
        yield Finding(rule.id, f"protected:{problem}", problem, 0, "limit")


def protected_problems(before, after, *, derived: bool = False) -> list[str]:
    """Protected source ranges shown in full before an automatic edit and cut by it (project_validator's rule; it
    comes before every Vidu rule, so the runtime enforces it whatever the rules say). ``derived``: the edit makes a
    new sequence (a Short), where such a range is whole or left out completely - never shown in part."""
    from project_validator import protected_violations  # The change rule alone: the validator asks after every step.
    return ([problem.message for problem in protected_violations(before, after, derived=derived)]
            + placed_over_protected(before, after))


# Nothing new over or inside a protected part (helper BAYAN, the owner's request 109: "no graphics over recitation";
# VALIDATE-M once saw a star icon there). Like a cut, this comes before every rule: an automatic edit is refused when
# it newly shows a graphic or an audible sound effect over a protected part, or a piece of one somewhere else (a
# verse as a hook). Captions, the Quran verse and translation tracks, a Brand Kit watermark and an adjustment layer
# are not "over" it. Music and zoom stay the owner's rules (No music under recitation, No zoom on recitation).
FRAME_MS = 40                    # Less than one frame (25 fps) more is the same.
_KEPT_TRACKS = ("quran verses", "quran translation")


def _merged_spans(project) -> list[tuple[int, int]]:
    spans = sorted((start, end) for start, end, _clip in _protected_spans(project))
    merged: list[list[int]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(start, end) for start, end in merged]


def _overlap_ms(intervals, spans) -> int:
    """How much of ``spans`` the union of ``intervals`` covers, in ms."""
    total = 0
    for low, high in spans:
        cuts = sorted((max(low, start), min(high, end)) for start, end in intervals if start < high and low < end)
        reach = low
        for start, end in cuts:
            if end > reach:
                total += end - max(start, reach)
                reach = end
    return total


def _graphic_over(project, clip, source, track) -> bool:
    """Whether ``clip`` shows a graphic over the picture (not a caption, verse card, watermark or adjustment)."""
    graphic = getattr(source, "graphic", None)
    if graphic is None or graphic.kind == "adjustment" or track is None or track.hidden:
        return False
    name = (track.name or "").casefold()
    return not (name.startswith("caption") or name in _KEPT_TRACKS
                or (source.name or "").casefold().endswith("watermark"))


def _protected_cover(project, spans) -> tuple[int, int]:
    """(ms of ``spans`` under a graphic, ms under an audible sound effect)."""
    from nasheeds import MUTED_DB, loudest_db
    sources, tracks = _sources(project), _tracks(project)
    graphics, sounds = [], []
    for clip in project.clips:
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        if clip.is_group or source is None or not getattr(clip, "enabled", True):
            continue
        if not any(clip.start_ms < end and start < clip.end_ms for start, end in spans):
            continue
        if _graphic_over(project, clip, source, track):
            graphics.append((clip.start_ms, clip.end_ms))
        elif (getattr(source, "sound_type", "") == "effects" and source.has_audio and track is not None
              and not track.muted and getattr(clip, "sound", True)):
            sounds += [(max(start, clip.start_ms), min(end, clip.end_ms)) for start, end in spans
                       if clip.start_ms < end and start < clip.end_ms
                       and loudest_db(project, clip, start, end) > MUTED_DB]
    return _overlap_ms(graphics, spans), _overlap_ms(sounds, spans)


def _shown(project) -> dict:
    """{(source id, protected start, protected end): ms of that protected range shown on the timeline}."""
    shown: dict = {}
    sources = _sources(project)
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if clip.is_group or source is None or not getattr(clip, "enabled", True) or not source.protected_ranges:
            continue
        clip_out = clip.in_ms + clip.duration_ms * float(getattr(clip, "speed", 1.0) or 1.0)
        for low, high in source.protected_ranges or []:
            part = min(high, clip_out) - max(low, clip.in_ms)
            if part > 0:
                key = (source.id, int(low), int(high))
                shown[key] = shown.get(key, 0) + part
    return shown


def placed_over_protected(before, after) -> list[str]:
    """What an automatic edit newly put over or inside a protected part, in plain words ([] when nothing)."""
    spans = _merged_spans(after)
    if not spans:
        return []
    problems = []
    old_graphics, old_sounds = _protected_cover(before, _merged_spans(before)) if before is not None else (0, 0)
    graphics, sounds = _protected_cover(after, spans)
    where = ", ".join(f"{start / 1000:g}-{end / 1000:g} s" for start, end in spans[:3])
    if graphics > old_graphics + FRAME_MS:
        problems.append(f"A graphic would be shown over a protected part (recitation or a quotation, {where} on the "
                        "timeline). Nothing is put over a protected part.")
    if sounds > old_sounds + FRAME_MS:
        problems.append(f"A sound effect would be heard over a protected part (recitation or a quotation, {where} on "
                        "the timeline). Nothing is put over a protected part.")
    earlier = _shown(before) if before is not None else {}
    for (source_id, low, high), ms in _shown(after).items():
        extra = ms - earlier.get((source_id, low, high), 0)
        whole = high - low
        if extra > FRAME_MS and min(extra % whole, whole - extra % whole) > FRAME_MS:
            name = after.source(source_id).name
            problems.append(f"Only a piece of the protected part of {name} ({low / 1000:g} to {high / 1000:g} s in "
                            "the media) would be shown again somewhere else. A protected part is shown whole or not "
                            "at all.")
    return problems


def _check_protected_zoom(project, rule, ctx):
    for start, end, clip in _protected_spans(project):
        for effect in clip.effects:
            if not effect.enabled or effect.kind not in ("transform", "zoom", "punch_in", "ken_burns"):
                continue
            local_start = start - clip.start_ms + getattr(clip, "effect_offset_ms", 0)
            local_end = end - clip.start_ms + getattr(clip, "effect_offset_ms", 0)
            keys = sorted(effect.keyframes.get("scale", []), key=lambda key: key.time_ms)
            if keys:  # The keyframes inside the range and the (linear) values where it starts and ends.
                values = [float(key.value) for key in keys if local_start <= key.time_ms <= local_end]
                values += [_value_at(keys, local_start), _value_at(keys, local_end)]
            else:
                values = [float(effect.params.get("scale", 1.0) or 1.0)]
            if effect.kind != "transform" or any(value > 1.001 for value in values):
                yield Finding(rule.id, f"zoom:{clip.id}:{start}", f"A zoom at {_clock(start)} falls on a protected "
                              "range (recitation or a quotation).", start, rule.kind)
                break


def _value_at(keys, time_ms: float) -> float:
    if time_ms <= keys[0].time_ms:
        return float(keys[0].value)
    for first, second in zip(keys, keys[1:]):
        if first.time_ms <= time_ms <= second.time_ms:
            span = max(1, second.time_ms - first.time_ms)
            return float(first.value) + (float(second.value) - float(first.value)) * (time_ms - first.time_ms) / span
    return float(keys[-1].value)


def plays_music(source) -> bool:
    """Whether media counts as music for "No music under recitation": its kind of sound is music (a nasheed too), or
    it is sound-only media with no kind chosen. The recitation itself is never music: media with protected ranges
    or word timings (speech), and media marked dialogue, effects or ambience, are not counted."""
    kind = getattr(source, "sound_type", "")
    if (not source.has_audio or kind in ("dialogue", "effects", "ambience") or getattr(source, "protected_ranges", None)
            or getattr(source, "transcript_words", None)):
        return False
    return kind == "music" or (source.media_type == "Audio" and not source.has_video)


def _check_protected_music(project, rule, ctx):
    """Music that can be heard under a protected range (recitation, a quotation) as it lies on the timeline. A clip
    that is silent there - its clip, track and volume-key gain at or below nasheeds.MUTED_DB, as Fit Nasheed leaves
    a nasheed (decision R15) - passes; so does a muted track or a clip whose sound is off."""
    from nasheeds import MUTED_DB, loudest_db
    spans = [(start, end) for start, end, _clip in _protected_spans(project)]
    if not spans:
        return
    sources, tracks = _sources(project), _tracks(project)
    for clip in project.clips:
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        if (clip.is_group or source is None or track is None or not plays_music(source)
                or track.muted or not getattr(clip, "enabled", True) or not getattr(clip, "sound", True)):
            continue
        for start, end in spans:
            if clip.start_ms < end and clip.end_ms > start and loudest_db(project, clip, start, end) > MUTED_DB:
                yield Finding(rule.id, f"music:{clip.id}:{start}", f"Music plays under the protected range at "
                              f"{_clock(start)} (recitation or a quotation).", max(start, clip.start_ms), rule.kind)
                break


def _check_audio_fades(project, rule, ctx):
    shortest = int(rule.action.get("min_fade_ms", 10))
    sources, tracks = _sources(project), _tracks(project)
    by_track: dict[str, list] = {}
    for clip in project.clips:
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        if clip.is_group or source is None or track is None or not source.has_audio or not getattr(clip, "enabled", True):
            continue
        if track.kind == "Video" and not getattr(clip, "sound", True):
            continue
        by_track.setdefault(clip.track_id, []).append(clip)
    for clips in by_track.values():
        clips.sort(key=lambda c: c.start_ms)
        for first, second in zip(clips, clips[1:]):
            if abs(second.start_ms - first.end_ms) > 1:
                continue  # Not a cut between two sounds.
            if first.audio_fade_out_ms < shortest or second.audio_fade_in_ms < shortest:
                yield Finding(rule.id, f"fade:{first.id}:{second.id}", f"The audio cut at {_clock(second.start_ms)} has "
                              f"no short fade (at least {shortest} ms).", second.start_ms, rule.kind)
    speech_tracks = {clip.track_id for clip in project.clips
                     if sources.get(clip.source_id) is not None and sources[clip.source_id].transcript_words}
    for track in project.tracks:
        if track.kind != "Audio" or track.id in speech_tracks or track.muted:
            continue
        music = [clip for clip in project.clips if clip.track_id == track.id and not clip.is_group
                 and sources.get(clip.source_id) is not None and not sources[clip.source_id].has_video]
        if music and speech_tracks and not (track.duck_under and track.duck_ratio > 0):
            yield Finding(rule.id, f"duck:{track.id}", f"The music on {track.name} is not ducked under speech.",
                          music[0].start_ms, rule.kind)


def _kit_paths(kit: dict, group: str) -> list[str]:
    paths = []
    for record in (kit.get(group) or {}).values() if isinstance(kit.get(group), dict) else []:
        path = record.get("path") if isinstance(record, dict) else None
        if path:
            paths.append(path)
    return paths


def _check_brand_kit(project, rule, ctx):
    kit = (ctx or {}).get("brand_kit")
    if not kit:
        return
    from brand_kit import aspect_of
    aspect = aspect_of(project.width, project.height)
    used = {str(source.path).casefold() for source in project.sources
            if any(clip.source_id == source.id for clip in project.clips)}
    used |= {str(source.graphic.text).casefold() for source in project.sources
             if getattr(source, "graphic", None) is not None and source.graphic.kind == "image"
             and any(clip.source_id == source.id for clip in project.clips)}
    for group in ("intro", "outro"):
        record = (kit.get(group) or {}).get(aspect)
        if isinstance(record, dict) and record.get("path") and str(record["path"]).casefold() not in used:
            yield Finding(rule.id, f"brand:{group}", f"The Brand Kit's {aspect} {group} is not in the sequence.",
                          0 if group == "intro" else project.duration_ms, rule.kind)
    logo_key = (kit.get("watermark") or {}).get("logo") or "primary"
    logo = (kit.get("logos") or {}).get(logo_key) or (kit.get("logos") or {}).get("primary")
    if isinstance(logo, dict) and logo.get("path") and str(logo["path"]).casefold() not in used:
        yield Finding(rule.id, "brand:watermark", "The Brand Kit's watermark is not on the sequence.", 0, rule.kind)


def _check_loudness(project, rule, ctx):
    """Needs an audio measurement of the mix (ctx["measure_loudness"]: project -> (LUFS, true peak dBTP)); the
    runtime supplies it when a plan changes sound, because it renders the mix."""
    measure = (ctx or {}).get("measure_loudness")
    if measure is None:
        return
    measured = measure(project)
    if not measured:
        return
    lufs, peak = measured
    target, tolerance = float(rule.action.get("target_lufs", -14.0)), float(rule.action.get("tolerance_lu", 1.0))
    if abs(lufs - target) > tolerance:
        yield Finding(rule.id, "lufs", f"The mix measures {lufs:.1f} LUFS (target {target:g} LUFS).", 0, rule.kind)
    if peak > float(rule.action.get("max_true_peak", -1.0)) + 0.05:
        yield Finding(rule.id, "true-peak", f"The mix peaks at {peak:.1f} dBTP (at most "
                      f"{float(rule.action.get('max_true_peak', -1.0)):g}).", 0, rule.kind)


# ----------------------------------------------------------------------------- the critic's own checks (Phase B)
# docs/PHASE_B_VISION.md section 3. Cutroom fixes what these find by itself (fixes() below) or, when it cannot,
# flags it for the review; so the critic counts their findings wherever it looked (the owner's own content too,
# not only what a plan changed) and they never go back to the model. The visual ones read what vision saw
# (ctx["vision"], a vision.Observations); a check that needs what is not there says so once (ctx["notes"], shown in
# the trace) and finds nothing - it never blocks.
SELF_CHECKS = ("faces", "black_under_title", "overlapping_graphics", "cut_inside_word", "safe_zones",
               "music_over_speech", "quote_cut", "burned_text", "look_away")
BLACK_LUMA = 16.0             # Mean luma (0-255) of the picture under the graphics below which it counts as black.
DUCK_THRESHOLD_DB = -34.0     # media_engine's ducking: sidechaincompress threshold 0.02 (about -34 dBFS).
LEVEL_BLOCK_MS = 50           # One block of a sound's level envelope (sound_envelope).
QUOTE_GAP_MS = 1500           # Arabic words closer than this belong to one quotation.
MIN_SHARED_MS = 500           # Music and speech sharing less time than this are not compared.
NO_VISION = "no frames were looked at (vision is not available here)."
NO_FACE_MODEL = ("no face model is installed (download it from the Reframe dialog), so the faces in the picture are "
                 "not known.")


def _note(ctx, text: str) -> None:
    """A check that cannot run says so once: the runtime shows ctx["notes"] in the trace."""
    notes = (ctx or {}).get("notes")
    if isinstance(notes, list) and text not in notes:
        notes.append(text)


def _seen(ctx, rule):
    """What vision saw (ctx["vision"]), or None after saying the rule could not be checked."""
    seen = (ctx or {}).get("vision")
    if seen is None:
        _note(ctx, f"'{rule.name}' was not checked: {NO_VISION}")
    return seen


# What the critic reads from vision.Observations, in one place: the sampled times, the faces and the graphic boxes
# at each (canvas pixels), and how black the picture under each title is.
def _times(seen) -> list[int]:
    times = getattr(seen, "times", None)
    return sorted(int(at) for at in (times() if callable(times) else times) or ())


def _faces_ready(seen) -> bool:
    return bool(getattr(seen, "faces_available", False))


# A detected face box is the face itself (YuNet: brows to chin, ear to ear); text keeps clear of the whole head -
# hair, ears, chin. Measured on the test portrait: YuNet 255 x 386 inside a head of about 300 x 420.
HEAD_MARGIN = (0.12, 0.10)   # Of the face's width at each side, of its height above and below.


def head_box(face) -> tuple[float, float, float, float]:
    """The keep-out area around a detected face: the face box widened by HEAD_MARGIN."""
    x, y, w, h = (float(value) for value in face[:4])
    dx, dy = w * HEAD_MARGIN[0], h * HEAD_MARGIN[1]
    return (x - dx, y - dy, w + 2 * dx, h + 2 * dy)


def _faces_at(seen, at_ms: int) -> list:
    """The heads to keep text off at a sampled time (head_box of each face vision saw)."""
    return [head_box(box) for box in (getattr(seen, "faces", None) or {}).get(at_ms, ())]


# His hands (his basics, point 7, 18 Nov 2026: "never put anything on my face" - nor on the hands he talks with). A
# talking speaker gestures in front of his chest, below his chin: the area of 2.6 face widths across and 2.2 face
# heights down from just under the beard (looked at on 12 frames of IMG_7230 / 7232 / 7233, his face about 0.42 of
# the frame's width: his hands showed under the beard, across the chest). No hand model is on this PC, so the
# gesture area stands for the hands; it counts while he gestures (ctx["still_hands"]: the sampled times where the
# picture there does not move, measured by edit_compile.still_hands; without it he is taken to gesture).
HAND_ZONE = (1.3, 1.15, 2.2)   # Half its width, its top below the face's top and its height: of the face's size.


def hands_box(face) -> tuple[float, float, float, float]:
    """The area in front of the chest where a speaker's hands move (x, y, w, h) for a detected face box."""
    x, y, w, h = (float(value) for value in face[:4])
    half, top, tall = HAND_ZONE
    middle = x + w / 2
    return (middle - half * w, y + top * h, 2 * half * w, tall * h)


def _hands_at(seen, at_ms: int, ctx=None, project=None) -> list:
    """The hands' areas to keep cards off at a sampled time - none where ctx["still_hands"] says he holds still:
    a set of times, or a function (project, time, face boxes) -> True when still (edit_compile.hands_moving)."""
    faces = list((getattr(seen, "faces", None) or {}).get(at_ms, ()))
    still = (ctx or {}).get("still_hands")
    if not faces:
        return []
    if callable(still):
        try:
            if project is not None and still(project, at_ms, faces):
                return []
        except Exception:  # noqa: BLE001 - not known to be still: he is taken to gesture
            pass
    elif at_ms in (still or ()):
        return []
    return [hands_box(box) for box in faces]


def _graphics_at(seen, at_ms: int) -> list:
    return [(str(clip_id), tuple(map(float, box[:4])), str(role))
            for clip_id, box, role in (getattr(seen, "graphics", None) or {}).get(at_ms, ())]


def _black_records(seen) -> dict:
    """{clip id: {"role", "start_ms", "end_ms", "samples", "black_fraction", "first_bright_ms"}} (vision)."""
    return getattr(seen, "black_under", None) or {}


def _area(box) -> float:
    return max(0.0, float(box[2])) * max(0.0, float(box[3]))


def _intersection(first, second) -> float:
    width = min(first[0] + first[2], second[0] + second[2]) - max(first[0], second[0])
    height = min(first[1] + first[3], second[1] + second[3]) - max(first[1], second[1])
    return width * height if width > 0 and height > 0 else 0.0


def _role_word(role: str) -> str:
    return {"lower_third": "lower third"}.get(role, role or "graphic")


def _check_faces(project, rule, ctx):
    """A caption, title or graphic whose box covers a face on a sampled frame where both show (canvas pixels:
    vision's faces of the picture under the graphics, the graphics' boxes at that time)."""
    seen = _seen(ctx, rule)
    if seen is None:
        return
    if not _faces_ready(seen):
        _note(ctx, f"'{rule.name}' was not checked: {NO_FACE_MODEL}")
        return
    reported = set()
    clips = {clip.id: clip for clip in project.clips}
    overlays = _overlay_clips(project)
    for at in _times(seen):
        faces = _faces_at(seen, at)
        if not faces:
            continue
        listed = _graphics_at(seen, at)
        known = {clip_id for clip_id, _box, _role in listed}
        # Vision lists text, shapes and cards; a motion overlay (icons, words, stages, layouts) is read here.
        listed += [(clip.id, (0.0, 0.0, float(project.width), float(project.height)), "graphic")
                   for clip in overlays if clip.start_ms <= at < clip.end_ms and clip.id not in known]
        hands = _hands_at(seen, at, ctx, project)
        for clip_id, box, role in listed:
            if clip_id in reported:
                continue
            if _covers_face(project, clips.get(clip_id), box, at, faces):
                reported.add(clip_id)
                yield Finding(rule.id, f"face:{clip_id}", f"The {_role_word(role)} at {_clock(at)} covers a face.",
                              at, rule.kind)
            elif role != "caption" and hands and _covers_hands(project, clips.get(clip_id), box, at, hands):
                reported.add(clip_id)
                yield Finding(rule.id, f"face:{clip_id}", f"The {_role_word(role)} at {_clock(at)} covers the "
                              "speaker's hands (where he moves them as he talks).", at, rule.kind)


# A motion overlay or a composition card is the size of the frame but draws only its layers (helper PRESETS' stages
# and speaker layouts, 16 Nov): the face check reads what it really draws (craft_checks.drawn_boxes), a layout's
# hole - the window where the speaker's own moved footage shows - covers nothing, and a layer that fills the whole
# frame (a full-screen stage: the picture is replaced for a moment, a cut-away) is not a graphic on a face.
FULL_FRAME_SHARE = 0.97


def _overlay_clips(project) -> list:
    """The motion overlay clips that show (enabled, on a shown track that is not a Captions track)."""
    sources, tracks = _sources(project), _tracks(project)
    found = []
    for clip in project.clips:
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        graphic = getattr(source, "graphic", None)
        if (graphic is None or graphic.kind != "motion_overlay" or clip.is_group or not getattr(clip, "enabled", True)
                or track is None or track.hidden or (track.name or "").casefold().startswith("caption")):
            continue
        found.append(clip)
    return found


def _drawn_at(project, clip, at_ms: int) -> tuple:
    """The boxes a compound graphic clip draws at ``at_ms`` (sequence pixels)."""
    import craft_checks
    frames = craft_checks.drawn_boxes(project, clip)
    found: tuple = ()
    for start, boxes in frames:
        if start > at_ms:
            break
        found = boxes
    return found


def _path_points(command) -> list[tuple[float, float]]:
    numbers = [float(value) for value in command[1:] if isinstance(value, (int, float))]
    return list(zip(numbers[0::2], numbers[1::2]))


def layout_holes(project, clip) -> list[tuple[float, float, float, float]]:
    """The holes of a motion overlay's stage (x, y, w, h in sequence pixels): every sub-path after the first of a
    filled path layer that does not move (motion_presets' speaker layouts cut the speaker's window out of their
    stage). [] for anything else."""
    try:
        graphic = project.source(clip.source_id).graphic
    except (KeyError, ValueError):
        return []
    plan = getattr(graphic, "overlay", None) if graphic is not None and graphic.kind == "motion_overlay" else None
    if not isinstance(plan, dict):
        return []
    scale_x = float(project.width or 1) / float(plan.get("width") or project.width or 1)
    scale_y = float(project.height or 1) / float(plan.get("height") or project.height or 1)
    holes = []
    for layer in plan.get("layers") or []:
        if (not isinstance(layer, dict) or layer.get("kind") != "shape" or layer.get("shape") != "path"
                or not layer.get("fill") or set(layer.get("transform") or {}) - {"opacity"} or layer.get("anchor")):
            continue
        parts: list[list] = []
        for command in layer.get("path") or []:
            if not isinstance(command, (list, tuple)) or not command:
                continue
            if command[0] == "M":
                parts.append([])
            if parts:
                parts[-1] += _path_points(command)
        for points in parts[1:]:
            if points:
                xs, ys = [x for x, _y in points], [y for _x, y in points]
                holes.append((min(xs) * scale_x, min(ys) * scale_y, (max(xs) - min(xs)) * scale_x,
                               (max(ys) - min(ys)) * scale_y))
    return holes


def _box_inside(inner, outer, slack: float = 1.0) -> bool:
    return (inner[0] >= outer[0] - slack and inner[1] >= outer[1] - slack
            and inner[0] + inner[2] <= outer[0] + outer[2] + slack
            and inner[1] + inner[3] <= outer[1] + outer[3] + slack)


HANDS_COVER_SHARE = 0.1   # A card over a tenth of the hands' area, or with a quarter of itself in it, covers them.
CARD_IN_HANDS_SHARE = 0.25


def _covers_hands(project, clip, box, at_ms: int, hands) -> bool:
    """Whether a card covers the speaker's hands; a speaker layout never does - he shows, hands and all, through
    its window (layout_holes)."""
    if clip is not None and layout_holes(project, clip):
        return False
    return _covers_face(project, clip, box, at_ms, hands, share=HANDS_COVER_SHARE, own_share=CARD_IN_HANDS_SHARE)


def _covers_face(project, clip, box, at_ms: int, faces, *, share: float = 0.02, own_share: float = 0.0) -> bool:
    """Whether the graphic ``clip`` (vision's ``box`` for it) covers one of ``faces`` - more than ``share`` of its
    area, or (``own_share`` > 0) that share of the graphic's own drawn box - at ``at_ms``."""
    boxes, holes = (box,), []
    source = None
    if clip is not None:
        try:
            source = project.source(clip.source_id)
        except (KeyError, ValueError):
            source = None
    graphic = getattr(source, "graphic", None)
    if graphic is not None and graphic.kind in ("composition", "motion_overlay"):
        boxes = _drawn_at(project, clip, at_ms)
        holes = layout_holes(project, clip)
        frame = float(project.width or 1) * float(project.height or 1)
        boxes = tuple(item for item in boxes if _area(item) < FULL_FRAME_SHARE * frame
                      or any(_box_inside(hole, item) for hole in holes))
    for item in boxes:
        for face in faces:
            covered = _intersection(item, face)
            covered -= sum(_intersection(hole, face) for hole in holes if _box_inside(hole, item))
            if covered > share * _area(face) or (own_share and covered > own_share * _area(item)):
                return True
    return False


def _placement(project):
    """Clip id -> (start, position in the project): the later of two graphics is the one placed later."""
    return {clip.id: (clip.start_ms, index) for index, clip in enumerate(project.clips)}


def _backdrop(project, clip_id: str, box, other) -> bool:
    """A shape behind another graphic on purpose (a panel holding a title): it holds nearly all of the other box."""
    clip = next((item for item in project.clips if item.id == clip_id), None)
    source = _sources(project).get(clip.source_id) if clip is not None else None
    graphic = getattr(source, "graphic", None)
    if graphic is None or graphic.kind not in ("rectangle", "ellipse", "rounded_rectangle", "shape", "path"):
        return False
    return _area(other) > 0 and _intersection(box, other) >= 0.9 * _area(other)


def _check_overlapping_graphics(project, rule, ctx):
    """Two text or graphic clips shown at the same time whose boxes intersect by more than ``max_overlap`` of the
    smaller one (a shape panel behind a title is not an overlap)."""
    seen = _seen(ctx, rule)
    if seen is None:
        return
    limit = float(rule.action.get("max_overlap", 0.10))
    order = _placement(project)
    reported = set()
    for at in _times(seen):
        shown = [item for item in _graphics_at(seen, at) if item[0] in order]
        for index, (first, first_box, first_role) in enumerate(shown):
            for second, second_box, second_role in shown[index + 1:]:
                if first == second:
                    continue
                earlier, later = sorted((first, second), key=order.get)
                key = f"overlap:{earlier}:{later}"
                smaller = min(_area(first_box), _area(second_box))
                if key in reported or smaller <= 0 or _intersection(first_box, second_box) <= limit * smaller:
                    continue
                if _backdrop(project, first, first_box, second_box) or _backdrop(project, second, second_box,
                                                                                  first_box):
                    continue
                reported.add(key)
                yield Finding(rule.id, key, f"A {_role_word(second_role)} and a {_role_word(first_role)} cover "
                              f"each other at {_clock(at)}.", at, rule.kind)


def _check_black_under_title(project, rule, ctx):
    """A title shown while the picture under it is black (mean luma under BLACK_LUMA) for more than ``max_black``
    of its time: vision's samples of the picture under each title (the timeline rendered without graphics)."""
    seen = _seen(ctx, rule)
    if seen is None:
        return
    share = float(rule.action.get("max_black", 0.5))
    clips = {clip.id: clip for clip in project.clips}
    titles = [(clips[clip_id], record) for clip_id, record in _black_records(seen).items()
              if clip_id in clips and record.get("role") in ("title", "lower_third")]
    for clip, record in sorted(titles, key=lambda item: (item[0].start_ms, item[0].id)):
        if float(record.get("black_fraction") or 0.0) > share:
            yield Finding(rule.id, f"black:{clip.id}", f"The title at {_clock(clip.start_ms)} sits on a black "
                          f"picture for most of its time.", clip.start_ms, rule.kind)


# ----- sound levels (music under speech)
_ENVELOPES: dict = {}


def sound_envelope(path):
    """The mean power of a file's sound per LEVEL_BLOCK_MS block (mono, 8 kHz, decoded once through FFmpeg and kept
    while the file is unchanged); None when it has no sound or cannot be read."""
    try:
        stat = Path(path).stat()
    except (OSError, TypeError, ValueError):
        return None
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key in _ENVELOPES:
        return _ENVELOPES[key]
    import subprocess
    import proc_guard
    import numpy as np
    import media_engine
    try:
        ffmpeg, _ffprobe = media_engine.discover_tools()
        done = proc_guard.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-vn",
                               "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"], capture_output=True, timeout=900,
                              **media_engine._process_options())
    except Exception:  # noqa: BLE001 - no FFmpeg, a timeout or an unreadable file: "cannot measure"
        return None
    samples = np.frombuffer(done.stdout, "<i2").astype(np.float64) / 32768.0
    if done.returncode != 0 or samples.size == 0:
        envelope = None
    else:
        block = 8 * LEVEL_BLOCK_MS
        count = samples.size // block
        envelope = (samples[:count * block].reshape(count, block) ** 2).mean(axis=1).tolist() if count else None
    if len(_ENVELOPES) > 32:
        _ENVELOPES.clear()
    _ENVELOPES[key] = envelope
    return envelope


def _level_db(envelope, ranges) -> float | None:
    """The level (dBFS) of a sound over source ranges [(start ms, end ms)] from its envelope."""
    import math
    total, count = 0.0, 0
    for start, end in ranges:
        first = max(0, int(start // LEVEL_BLOCK_MS))
        last = min(len(envelope), int(math.ceil(end / LEVEL_BLOCK_MS)))
        if last > first:
            total += sum(envelope[first:last])
            count += last - first
    if not count:
        return None
    return 10 * math.log10(max(total / count, 1e-12))


def _to_source(clip, timeline_ms: float) -> float:
    return clip.in_ms + (timeline_ms - clip.start_ms) * float(getattr(clip, "speed", 1.0) or 1.0)


def _audible_clips(project):
    """(speech clips, music clips) that sound: speech has a transcript; music is an audio file without one."""
    sources, tracks = _sources(project), _tracks(project)
    speech, music = [], []
    for clip in project.clips:
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        if (clip.is_group or source is None or track is None or track.muted or not getattr(clip, "enabled", True)
                or not source.has_audio or (track.kind == "Video" and not getattr(clip, "sound", True))):
            continue
        if source.transcript_words:
            speech.append(clip)
        elif source.media_type == "Audio" and not source.has_video and track.kind == "Audio":
            music.append(clip)
    return speech, music


def _in_ranges(start: float, end: float, ranges) -> bool:
    return ranges is None or any(start < b and end > a for a, b in ranges)


def music_levels(project, ctx=None) -> list[dict] | None:
    """Every place music and speech play together (at least MIN_SHARED_MS): {"music", "speech" (clips), "at_ms",
    "speech_db" (its words only), "music_db" (as heard: after the ducking the mixer applies), "raw_db" (before
    ducking), "ducked"}; levels with the clip and track gains. ctx["sound_envelope"] (path -> envelope) replaces
    the measurement in tests; ctx["changed"] limits it to those timeline ranges. None when music and speech meet
    but nothing could be measured."""
    speech, music = _audible_clips(project)
    if not speech or not music:
        return []
    ctx = ctx or {}
    measure = ctx.get("sound_envelope") or sound_envelope
    changed = ctx.get("changed")
    sources, tracks = _sources(project), _tracks(project)
    envelopes: dict = {}

    def envelope(source):
        if source.id not in envelopes:
            envelopes[source.id] = measure(source.path)
        return envelopes[source.id]
    found, measured, met = [], False, False
    for voice in speech:
        voice_source, voice_track = sources[voice.source_id], tracks[voice.track_id]
        for song in music:
            start, end = max(voice.start_ms, song.start_ms), min(voice.end_ms, song.end_ms)
            if end - start < MIN_SHARED_MS or not _in_ranges(start, end, changed):
                continue
            first, last = _to_source(voice, start), _to_source(voice, end)
            words = [(max(first, w[0]), min(last, w[1])) for w in voice_source.transcript_words
                     if len(w) >= 2 and w[0] < last and w[1] > first]
            if not words:
                continue
            met = True
            voice_envelope, song_envelope = envelope(voice_source), envelope(sources[song.source_id])
            if not voice_envelope or not song_envelope:
                continue
            voice_db = _level_db(voice_envelope, words)
            song_db = _level_db(song_envelope, [(_to_source(song, start), _to_source(song, end))])
            if voice_db is None or song_db is None:
                continue
            measured = True
            voice_db += voice.audio_gain_db + voice_track.gain_db
            song_track = tracks[song.track_id]
            raw = song_db + song.audio_gain_db + song_track.gain_db
            ducked = bool(song_track.duck_under == voice_track.id and song_track.duck_ratio > 0)
            reduction = (max(0.0, voice_db - DUCK_THRESHOLD_DB) * (1 - 1 / max(1.0, song_track.duck_ratio))
                         if ducked else 0.0)
            found.append({"music": song, "speech": voice, "at_ms": int(start), "speech_db": round(voice_db, 2),
                          "music_db": round(raw - reduction, 2), "raw_db": round(raw, 2), "ducked": ducked})
    if met and not measured:
        return None
    return found


def _check_music_over_speech(project, rule, ctx):
    """Music within ``min_db`` of the voice (or louder) where both play, measured on the files' sound."""
    margin = float(rule.action.get("min_db", 6.0))
    pairs = music_levels(project, ctx)
    if pairs is None:
        _note(ctx, f"'{rule.name}' was not checked: the sound of the music or the speech could not be measured "
                   "(is the media offline?).")
        return
    for pair in pairs:
        difference = pair["music_db"] - pair["speech_db"]
        if difference > -margin:
            words = (f"{difference:.0f} dB louder than" if difference > 0.5 else
                     f"only {-difference:.0f} dB under" if difference < -0.5 else "as loud as")
            yield Finding(rule.id, f"music:{pair['music'].id}:{pair['speech'].id}", f"The music at "
                          f"{_clock(pair['at_ms'])} is {words} the speech (at least {margin:g} dB under).",
                          pair["at_ms"], rule.kind)


# ----- Arabic quotations (cut in the middle)
_ARABIC_SCRIPT = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_URDU_LETTERS = frozenset("ٹڈڑںےہھیکگۂۓپچ"
                          "ژ")   # Urdu (and Persian) letters Arabic does not write.
_ARABIC_LETTERS = frozenset("يكةىهأإٱ"
                            "ًٌٍَُِّْٰ")  # Arabic letters and harakat.


def _script(word: str) -> str:
    """"arabic", "urdu", "script" (Arabic script either language could write) or "other"."""
    if not _ARABIC_SCRIPT.search(word):
        return "other"
    if any(letter in _URDU_LETTERS for letter in word):
        return "urdu"
    if any(letter in _ARABIC_LETTERS for letter in word):
        return "arabic"
    return "script"


def quotations(source) -> list[tuple[int, int]]:
    """Source ranges that stay whole: Arabic quotations in the transcript (two or more Arabic words in a row, each
    closer than QUOTE_GAP_MS to the next; in an English talk any Arabic script counts, in an Urdu talk only words
    with Arabic letters or harakat do - a word either language could write joins a quotation between two of them,
    never at its edges, where it is more likely Urdu) and the source's protected ranges (recitation, marked
    quotations)."""
    words = sorted((int(item[0]), int(item[1]), str(item[2])) for item in getattr(source, "transcript_words", None)
                   or [] if len(item) >= 3)
    kinds = [_script(text) for _start, _end, text in words]
    urdu_talk = "urdu" in kinds
    spans, run = [], []

    def close():
        if urdu_talk:
            while run and kinds[run[0]] != "arabic":
                run.pop(0)
            while run and kinds[run[-1]] != "arabic":
                run.pop()
        if sum(1 for index in run if kinds[index] == "arabic" or not urdu_talk) >= 2:
            spans.append((words[run[0]][0], words[run[-1]][1]))
        run.clear()
    for index, kind in enumerate(kinds):
        if kind in ("arabic", "script") and (not run or words[index][0] - words[run[-1]][1] <= QUOTE_GAP_MS):
            run.append(index)
            continue
        close()
        if kind in ("arabic", "script"):
            run.append(index)
    close()
    spans += [(int(start), int(end)) for start, end in getattr(source, "protected_ranges", None) or []]
    return sorted(set(spans))


def _speed(clip) -> float:
    return float(getattr(clip, "speed", 1.0) or 1.0)


def _continues(project, clip, side: str, edge: int) -> bool:
    """Whether the picture and sound go on seamlessly across a clip edge (a split, not a cut): the clip after it on
    the track starts where it ends at the same source time, or the clip before it ends so."""
    for other in project.clips:
        if (other.id == clip.id or other.track_id != clip.track_id or other.source_id != clip.source_id
                or other.is_group or _speed(other) != _speed(clip)):
            continue
        if side == "out" and other.start_ms == clip.end_ms and abs(other.in_ms - edge) <= 1:
            return True
        if side == "in" and other.end_ms == clip.start_ms \
                and abs(round(other.in_ms + other.duration_ms * _speed(other)) - edge) <= 1:
            return True
    return False


def _edges(project, clip, source) -> list[tuple[str, int]]:
    """A clip's cut points in its source: ("in", ms) and ("out", ms), leaving out the source's own start and end
    and the seamless joins of a split clip."""
    edges = []
    if clip.in_ms > getattr(source, "source_in_ms", 0) + 40 and not _continues(project, clip, "in", clip.in_ms):
        edges.append(("in", clip.in_ms))
    clip_out = round(clip.in_ms + clip.duration_ms * _speed(clip))
    if clip_out < source.duration_ms - 40 and not _continues(project, clip, "out", clip_out):
        edges.append(("out", clip_out))
    return edges


def _check_quote_cut(project, rule, ctx):
    """A cut inside an Arabic quotation (or a protected range): the rest of it is missing from the sequence."""
    sources = _sources(project)
    spans_of: dict[str, list] = {}
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if clip.is_group or source is None or not getattr(clip, "enabled", True):
            continue
        if source.id not in spans_of:
            spans_of[source.id] = quotations(source)
        for side, edge in _edges(project, clip, source) if spans_of[source.id] else ():
            for start, end in spans_of[source.id]:
                if start + 20 < edge < end - 20:
                    at = _on_timeline(clip, edge)
                    # Plan v2 B5: the part of the quotation this clip shows, as a time range on the timeline.
                    clip_out = clip.in_ms + clip.duration_ms * _speed(clip)
                    shown = (_on_timeline(clip, max(start, clip.in_ms)), _on_timeline(clip, min(end, clip_out)))
                    yield Finding(rule.id, f"quote:{clip.id}:{side}:{start}", f"A cut at {_clock(at)} falls inside "
                                  f"an Arabic quotation or a protected range (only {_clock(shown[0])} to "
                                  f"{_clock(shown[1])} of it is left here): keep it whole.", at, rule.kind)
                    break


# ----- a Short keeps the speaker's meaning (plan v2 B5, section 6.4 row 2; the owner's decision R17)
SENTENCE_END = (".", "!", "?", "۔", "؟", "…", "।")
SENTENCE_GAP_MS = 700       # A silence this long between two words ends a sentence too (Urdu transcripts often have
                            # no full stops).
MEANING_REACH_MS = 1500     # How far beside a cut a removed "not" / "except" / "but" still bends the kept words.
CITATION_REACH_MS = 5000    # How long before a quotation its citation ("Allah says", "the Prophet said") starts.
# Words that turn a sentence round: English, Roman Urdu / Hindi, Urdu, Arabic and Hindi script (compared through
# speech_cleanup.normalize, so spelling variants of Urdu and Arabic letters match).
NEGATION_WORDS = ("not", "no", "never", "nor", "neither", "none", "nothing", "nobody", "without", "except", "but",
                  "unless", "cannot", "nahi", "nahin", "nahee", "mat", "lekin", "magar", "siwaye", "siwae", "siwa",
                  "baghair", "bagair", "balkay", "balke", "balki", "warna", "نہیں", "نہ", "مت", "لیکن", "مگر",
                  "سوائے", "سوا", "بغیر", "بلکہ", "ورنہ", "لا", "ليس", "لم", "لن", "إلا", "الا", "لكن", "غير", "بل",
                  "नहीं", "न", "मत", "लेकिन", "मगर", "सिवाय", "बिना", "बल्कि", "वरना")
# Words that say who is quoted: the citation a quotation or a verse keeps.
CITATION_WORDS = ("quran", "qur'an", "koran", "allah", "prophet", "messenger", "hadith", "hadees", "verse", "ayah",
                  "ayat", "surah", "says", "said", "narrated", "reported", "farmaya", "farmata", "farmate",
                  "farmatay", "irshad", "rasool", "rasul", "nabi", "qala", "فرمایا", "فرماتا", "فرماتے", "ارشاد",
                  "قرآن", "حدیث", "آیت", "سورہ", "سورة", "رسول", "نبی", "اللہ", "کہا", "قال", "يقول", "تعالى",
                  "الله", "फरमाया", "कुरान", "क़ुरान", "हदीस", "अल्लाह", "नबी", "रसूल", "आयत")
_FOLDED: dict = {}


def _folded(name: str, words) -> frozenset:
    """A word list as speech_cleanup.normalize writes words (made once)."""
    if name not in _FOLDED:
        from speech_cleanup import normalize
        _FOLDED[name] = frozenset(normalize(word) for word in words if normalize(word))
    return _FOLDED[name]


def _unit_words(text: str) -> list[str]:
    from speech_cleanup import normalize
    return normalize(text).split()


def _turns(text: str) -> str:
    """The first word of ``text`` that turns a sentence round ("not", "except", "nahin"...) as it is written there
    (without its punctuation), or ""."""
    from speech_cleanup import normalize
    negations = _folded("negations", NEGATION_WORDS)
    for token in text.split():
        for word in normalize(token).split():
            if word in negations or word.endswith(("n't", "n’t")):
                return token.strip(".,!?;:'\"()[]«»،؛؟۔")
    return ""


def _cites(text: str) -> bool:
    citations = _folded("citations", CITATION_WORDS)
    return any(word in citations for word in _unit_words(text))


def _units(source) -> list[tuple[int, int, str]]:
    """What a sentence is read from: the source's words (transcript_words), else its transcript's cues, sorted."""
    items = getattr(source, "transcript_words", None) or getattr(source, "transcript", None) or []
    return sorted((int(item[0]), int(item[1]), str(item[2])) for item in items if len(item) >= 3)


def _ends_sentence(units, index: int, gap_ms: int = SENTENCE_GAP_MS) -> bool:
    """Whether a sentence ends after units[index]: its text ends with a full stop (or ? ! ۔ ؟), or the next word
    comes ``gap_ms`` or more later, or there is no next word."""
    text = units[index][2].strip().rstrip("\"'”’»)]}")
    if text.endswith(SENTENCE_END):
        return True
    return index + 1 >= len(units) or units[index + 1][0] - units[index][1] >= gap_ms


def _spoken(project) -> tuple[list, dict]:
    """(the clips whose sound is heard and whose media has words - what a Short says -, {source id: its units}),
    each source's words read and sorted once."""
    sources = _sources(project)
    units: dict[str, list] = {}
    clips = []
    for clip in project.clips:
        source = sources.get(clip.source_id)
        if (clip.is_group or source is None or not getattr(clip, "enabled", True) or not getattr(clip, "sound", True)
                or not getattr(source, "has_audio", True)):
            continue
        if source.id not in units:
            units[source.id] = _units(source)
        if units[source.id]:
            clips.append(clip)
    return clips, {ident: found for ident, found in units.items() if found}


def _heard(clips) -> dict[str, list[tuple[float, float]]]:
    """{source id: the source ranges heard somewhere in the sequence} of the speech clips (_spoken)."""
    heard: dict[str, list] = {}
    for clip in clips:
        heard.setdefault(clip.source_id, []).append((clip.in_ms, clip.in_ms + clip.duration_ms * _speed(clip)))
    return heard


def _kept(unit, ranges) -> bool:
    """Whether at least half of a word (or cue) is heard."""
    start, end = unit[0], unit[1]
    length = max(1, end - start)
    return any(min(end, b) - max(start, a) >= length / 2 for a, b in ranges)


def _quoted(units, first: int, last: int, limit: int = 60) -> str:
    text = " ".join(unit[2].strip() for unit in units[first:last + 1] if unit[2].strip())
    return text if len(text) <= limit else "..." + text[-limit:].lstrip()


def _check_short_ending(project, rule, ctx):
    """A Short that ends in the middle of a sentence: the last words heard are not a sentence's end (no full stop
    and the next word follows within ``gap_ms``), or the end falls inside a word."""
    if not _vertical(project):
        return
    gap = int(rule.action.get("gap_ms", SENTENCE_GAP_MS))
    clips, units_of = _spoken(project)
    if not clips:
        return
    last = max(clips, key=lambda clip: (clip.end_ms, clip.start_ms))
    source = _sources(project)[last.source_id]
    out = round(last.in_ms + last.duration_ms * _speed(last))
    if out >= source.duration_ms - 40 or _continues(project, last, "out", out):
        return
    import bisect
    units = units_of[source.id]
    index = bisect.bisect_left([unit[0] for unit in units], out - 20) - 1  # The last word started before the end.
    if index < 0 or units[index][1] < last.in_ms:
        return
    inside = units[index][1] > out + 20
    if not inside and _ends_sentence(units, index, gap):
        return
    first = index
    while first > 0 and not _ends_sentence(units, first - 1, gap) and units[first - 1][0] >= last.in_ms:
        first -= 1
    finish = index
    while finish + 1 < len(units) and not _ends_sentence(units, finish, gap):
        finish += 1
    start = _on_timeline(last, max(units[first][0], last.in_ms))
    later = max(0.0, (units[finish][1] - out) / 1000)
    yield Finding(rule.id, f"ending:{source.id}:{out}",
                  f"From {_clock(start)} to {_clock(last.end_ms)} the Short ends in the middle of a sentence "
                  f"('{_quoted(units, first, index)}'): end it where the speaker finishes the sentence "
                  f"({later:.1f} s later in the recording), or on an earlier whole sentence.", start, rule.kind,
                  last.end_ms)


def _turned_word(units, order, heard, reach_end, *, stop_before) -> tuple[int, str] | None:
    """The first word in ``order`` (indexes walking away from a cut) that is not heard anywhere and turns the
    sentence round, while the words stay within ``reach_end(unit)`` and in the same sentence (``stop_before(index)``
    says the sentence ends there); None when there is none."""
    for index in order:
        if not reach_end(units[index]) or _kept(units[index], heard):
            return None
        word = _turns(units[index][2])
        if word:
            return index, word
        if stop_before(index):
            return None
    return None


def _check_meaning_cut(project, rule, ctx):
    """A cut that removes a word turning the sentence round ("not", "except", "but", "nahin"...) right before the
    words kept after it, or right after the words kept before it, in the same sentence: the kept words may now say
    the opposite of what the speaker meant."""
    import bisect
    reach = int(rule.action.get("reach_ms", MEANING_REACH_MS))
    clips, units_of = _spoken(project)
    sources, heard = _sources(project), _heard(clips)
    starts_of = {ident: [unit[0] for unit in units] for ident, units in units_of.items()}
    reported = set()  # (source id, the removed word's start): one finding per removed word, from either side.
    for clip in clips:
        source = sources[clip.source_id]
        units, starts = units_of[source.id], starts_of[source.id]
        for side, edge in _edges(project, clip, source):
            at = _on_timeline(clip, edge)
            if side == "in":
                kept_first = bisect.bisect_left(starts, edge - 20)  # The first word heard after the in-point.
                if kept_first >= len(units) or kept_first == 0 or _ends_sentence(units, kept_first - 1):
                    continue
                turned = _turned_word(units, range(kept_first - 1, -1, -1), heard[source.id],
                                      lambda unit: unit[1] >= edge - reach,
                                      stop_before=lambda index: index == 0 or _ends_sentence(units, index - 1))
                if turned is None or (source.id, units[turned[0]][0]) in reported:
                    continue
                reported.add((source.id, units[turned[0]][0]))
                kept_last = min(len(units) - 1, kept_first + 4)
                until = min(clip.end_ms, _on_timeline(clip, units[kept_last][1]))
                yield Finding(rule.id, f"meaning:{source.id}:in:{units[turned[0]][0]}",
                              f"The cut at {_clock(at)} removes '{turned[1]}' right before the kept words "
                              f"'{_quoted(units, kept_first, kept_last, 40)}' (from {_clock(at)} to "
                              f"{_clock(until)}): the sentence may now say the opposite of what the speaker meant. "
                              "Keep that word, or cut the whole sentence.", at, rule.kind, until)
            else:
                kept_last = bisect.bisect_left(starts, edge - 20) - 1  # The last word heard before the out-point.
                if kept_last < 0 or kept_last + 1 >= len(units) or _ends_sentence(units, kept_last):
                    continue
                turned = _turned_word(units, range(kept_last + 1, len(units)), heard[source.id],
                                      lambda unit: unit[0] <= edge + reach,
                                      stop_before=lambda index: _ends_sentence(units, index))
                if turned is None or (source.id, units[turned[0]][0]) in reported:
                    continue
                reported.add((source.id, units[turned[0]][0]))
                kept_first = max(0, kept_last - 4)
                since = max(clip.start_ms, _on_timeline(clip, units[kept_first][0]))
                yield Finding(rule.id, f"meaning:{source.id}:out:{units[turned[0]][0]}",
                              f"The cut at {_clock(at)} removes '{turned[1]}' right after the kept words "
                              f"'{_quoted(units, kept_first, kept_last, 40)}' (from {_clock(since)} to "
                              f"{_clock(at)}): without it the sentence says more than the speaker meant. Keep the "
                              "rest of the sentence, or cut the whole sentence.", since, rule.kind, at)


def _timeline_span(clips, source_id: str, start: int, end: int):
    """(timeline start, timeline end) of the first speech clip that shows source time [start, end), or None."""
    for clip in sorted(clips, key=lambda item: (item.start_ms, item.id)):
        clip_out = clip.in_ms + clip.duration_ms * _speed(clip)
        if clip.source_id == source_id and clip.in_ms < end and clip_out > start:
            return (_on_timeline(clip, max(start, clip.in_ms)), _on_timeline(clip, min(end, clip_out)))
    return None


def _citation(units, starts, quote_start: int, reach: int) -> list:
    """The words before a quotation that say who is quoted ("Allah says", "Rasool Allah ne farmaya"): within
    ``reach`` ms before it and after the full stop of the sentence before."""
    import bisect
    citing = []
    index = bisect.bisect_left(starts, quote_start) - 1
    while index >= 0 and units[index][0] >= quote_start - reach:
        if _cites(units[index][2]):
            citing.append(units[index])
        if index > 0 and units[index - 1][2].strip().rstrip("\"'”’»)]}").endswith(SENTENCE_END):
            break
        index -= 1
    return citing


def _check_citation_whole(project, rule, ctx):
    """A quotation or verse heard whole without who said it (its citation - "Allah says", "the Prophet said",
    "farmaya" - within ``reach_ms`` before it, in the same sentence, is cut), or the citation heard with the
    quotation cut out."""
    reach = int(rule.action.get("reach_ms", CITATION_REACH_MS))
    clips, units_of = _spoken(project)
    sources = _sources(project)
    for source_id, ranges in _heard(clips).items():
        units = units_of[source_id]
        starts = [unit[0] for unit in units]
        for quote_start, quote_end in quotations(sources[source_id]):
            citing = _citation(units, starts, quote_start, reach)
            if not citing:
                continue
            whole = any(a <= quote_start + 20 and b >= quote_end - 20 for a, b in ranges)
            some = any(a < quote_end and b > quote_start for a, b in ranges)
            heard_citing = [unit for unit in citing if _kept(unit, ranges)]
            words = " ".join(unit[2].strip() for unit in reversed(citing))[:40]
            if whole and not heard_citing:
                span = _timeline_span(clips, source_id, quote_start, quote_end)
                if span is not None:
                    yield Finding(rule.id, f"citation:{source_id}:{quote_start}",
                                  f"From {_clock(span[0])} to {_clock(span[1])} the quotation is kept without its "
                                  f"citation ('{words}'), so the viewer does not hear who said it. Keep the "
                                  "citation before it, or leave the quotation out.", span[0], rule.kind, span[1])
            elif heard_citing and not some:
                span = _timeline_span(clips, source_id, heard_citing[-1][0], heard_citing[0][1])
                if span is not None:
                    yield Finding(rule.id, f"cited:{source_id}:{quote_start}",
                                  f"From {_clock(span[0])} to {_clock(span[1])} the citation ('{words}') is kept but "
                                  "the quotation it introduces is cut out. Keep the whole quotation after it, or "
                                  "cut the citation too.", span[0], rule.kind, span[1])


# ----------------------------------------------------------------------------- readability (plan v2 B6, row 9)
WHY = {
    "reading_speed": "a caption faster than about 20 characters a second (22 in Hindi) is skipped by the eye",
    "caption_duration": "a caption shorter than 0.7 s is gone before the eye has found it",
    "title_hold": "a title needs about 1.5 s to be noticed, plus the time to read it",
    "text_size": "text under 28 px at 1080p cannot be read on a phone",
    "safe_margins": "text at the very edge is cut by TV overscan and by a phone's rounded corners",
    "text_contrast": "text under 4.5:1 contrast with what is behind it is hard to read (WCAG AA)",
    "burned_text": "words over words cannot be read: it covers text that is already in the picture",
    "look_away": "a cut on a glance at the notes looks like a mistake; a cut where the speaker looks at the camera "
                 "looks meant",
}
OUTLINE_SHARE = 0.0025   # The outline the contrast fix adds: this share of the frame's height (2.7 px at 1080p).
MIN_OUTLINE_1080 = 1.5   # An outline thinner than this at 1080p does not count as the text's backdrop.


def reading_ms(text: str, max_cps: float) -> int:
    """How long ``text`` takes to read at ``max_cps`` characters a second (whole milliseconds); the characters are
    counted as subtitles counts them (base letters only in Arabic script)."""
    from subtitles import reading_characters
    characters = reading_characters(text)
    return int(math.ceil(characters / max(0.1, float(max_cps)) * 1000)) if characters else 0


def _px_at_1080(project, size: float) -> float:
    return float(size) * 1080.0 / max(1.0, float(project.height))


def _check_title_hold(project, rule, ctx):
    shortest, cps = int(rule.action.get("min_ms", 1500)), float(rule.action.get("max_cps", 17.0))
    for pieces, role in _text_runs(project):
        if role == "caption":
            continue
        (clip, graphic), shown = pieces[0], pieces[-1][0].end_ms - pieces[0][0].start_ms
        needed = shortest + reading_ms(graphic.text, cps)
        if shown < needed - 1:
            yield Finding(rule.id, f"hold:{clip.id}", f"The {role.replace('_', ' ')} at {_clock(clip.start_ms)} shows "
                          f"for {shown / 1000:.2f} s; it needs {needed / 1000:.2f} s ({WHY['title_hold']}).",
                          clip.start_ms, rule.kind)


def _check_text_size(project, rule, ctx):
    minimum = float(rule.action.get("min_px", 28))
    for (clip, *_rest), graphic, role in _text_looks(project):
        shown = _px_at_1080(project, graphic.font_size)
        if shown < minimum - 0.5:
            yield Finding(rule.id, f"size:{clip.id}", f"The {role.replace('_', ' ')} at {_clock(clip.start_ms)} uses "
                          f"{shown:.0f} px text at 1080p (at least {minimum:g} px: {WHY['text_size']}).",
                          clip.start_ms, rule.kind)
    yield from _card_letters(project, rule, minimum)


def _card_letters(project, rule, minimum: float):
    """A card (a motion overlay) whose main words - its biggest text - have letters, measured when they have settled
    (craft_checks.text_heights: on the drawn frame where it can be drawn), smaller than the letters of a ``minimum``
    px font on a 1080 px frame (the frame's shorter side: a phone shows a Short 1080 px wide). Its own key
    ("letters:"), so no font fix is tried on a card: it is reported."""
    import craft_checks
    wanted = minimum * craft_checks.LETTER_SHARE
    for clip in _overlay_clips(project):
        plan = getattr(_sources(project)[clip.source_id].graphic, "overlay", None)
        if not isinstance(plan, dict):
            continue
        try:
            heights = craft_checks.text_heights(plan)
        except Exception:  # noqa: BLE001 - a plan the checker cannot read is judged elsewhere
            continue
        if not heights:
            continue
        scale = float(project.height or 1) / float(plan.get("height") or project.height or 1)
        item = max(heights, key=lambda entry: entry["letters"])
        shown = item["letters"] * scale * 1080.0 / max(1.0, float(min(project.width, project.height)))
        if shown < wanted - 0.5:
            words = " ".join(item["text"].replace(" ", "").split())[:40]
            yield Finding(rule.id, f"letters:{clip.id}", f"The card at {_clock(clip.start_ms)} shows \"{words}\" in "
                          f"letters {shown:.0f} px high on a 1080 px wide phone frame (at least {wanted:.0f} px, the "
                          f"letters of a {minimum:g} px font: {WHY['text_size']}).", clip.start_ms, rule.kind)


def _margin_box(project, rule) -> tuple[float, float]:
    margin = float(rule.action.get("margin", 0.05))
    return float(project.width) * margin, float(project.height) * margin


def _check_safe_margins(project, rule, ctx):
    mx, my = _margin_box(project, rule)
    width, height = float(project.width), float(project.height)
    for (clip, *_rest), graphic, role in _text_looks(project):
        x, y, w, h = float(graphic.x), float(graphic.y), float(graphic.width), float(graphic.height)
        if x < mx - 1 or y < my - 1 or x + w > width - mx + 1 or y + h > height - my + 1:
            yield Finding(rule.id, f"margin:{clip.id}", f"The {role.replace('_', ' ')} at {_clock(clip.start_ms)} "
                          f"reaches into the {rule.action.get('margin', 0.05) * 100:g} % safe margin at the frame's "
                          f"edge ({WHY['safe_margins']}).", clip.start_ms, rule.kind)


def relative_luminance(colour: str) -> float:
    """WCAG relative luminance (0 black .. 1 white) of an #rrggbb colour."""
    text = str(colour).lstrip("#")
    if len(text) != 6:
        raise ValueError(f"Not an #rrggbb colour: {colour}")
    channels = []
    for index in range(3):
        value = int(text[index * 2:index * 2 + 2], 16) / 255.0
        channels.append(value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio (1 .. 21) between two #rrggbb colours."""
    a, b = relative_luminance(first), relative_luminance(second)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


def _grey(luma: float) -> str:
    value = max(0, min(255, int(round(float(luma)))))
    return f"#{value:02x}{value:02x}{value:02x}"


def text_backdrop(project, clip, graphic, ctx=None):
    """(colour, words) of what the text is read against: its background box, else an outline at least 1.5 px
    thick at 1080p, else the picture's average brightness where the critic measured it (ctx["frame_luma"]);
    (None, "") when nothing is known - then the contrast is not judged."""
    if graphic.background:
        return str(graphic.background), "background box"
    if float(graphic.stroke_width or 0) and _px_at_1080(project, graphic.stroke_width) >= MIN_OUTLINE_1080:
        return str(graphic.stroke_color), "outline"
    measure = (ctx or {}).get("frame_luma")
    if measure is not None:
        try:
            luma = measure(project, clip.start_ms + min(clip.duration_ms // 2, 500))
        except Exception:  # noqa: BLE001 - a measurement that fails is no backdrop
            luma = None
        if luma is not None:
            return _grey(luma), "picture (its average brightness)"
    return None, ""


def _check_text_contrast(project, rule, ctx):
    minimum = float(rule.action.get("min_ratio", 4.5))
    for (clip, *_rest), graphic, role in _text_looks(project):
        against, how = text_backdrop(project, clip, graphic, ctx)
        if against is None:
            continue
        try:
            ratio = contrast_ratio(graphic.color, against)
        except ValueError:
            continue
        if ratio < minimum - 0.01:
            yield Finding(rule.id, f"contrast:{clip.id}", f"The {role.replace('_', ' ')} at {_clock(clip.start_ms)} "
                          f"has {ratio:.1f}:1 contrast against its {how} (at least {minimum:g}:1: "
                          f"{WHY['text_contrast']}).", clip.start_ms, rule.kind)


NO_BURNED_TEXT = "the picture under the captions was not searched for text (no frames were looked at here)."


def _burned_times(clip) -> list[int]:
    """Where a caption or title is checked for text under it: near its start, its middle and near its end."""
    edge = min(200, clip.duration_ms // 4)
    return sorted({clip.start_ms + edge, clip.start_ms + clip.duration_ms // 2, clip.end_ms - 1 - edge})


def _burned_boxes(ctx, project, at_ms: int) -> list:
    """The text boxes in the picture under the graphics at a time (canvas pixels) from ctx["burned_text"]
    (burned_text.finder()); [] when that frame is unknown."""
    found = ctx["burned_text"](project, int(at_ms))
    return [tuple(map(float, box[:4])) for box in found or () if _area(box) > 0]


def _check_burned_text(project, rule, ctx):
    """A caption or title whose box covers text already in the picture (more than ``max_overlap`` of the smaller
    box) at its start, middle or end: ctx["burned_text"] (project, timeline ms) -> boxes renders the picture
    under the graphics and finds its text without a model (burned_text.boxes_under)."""
    if (ctx or {}).get("burned_text") is None:
        _note(ctx, f"'{rule.name}' was not checked: {NO_BURNED_TEXT}")
        return
    limit = float(rule.action.get("max_overlap", 0.10))
    changed = ctx.get("changed")
    for clip, _graphic, role in sorted(_text_clips(project), key=lambda item: (item[0].start_ms, item[0].id)):
        box = _plain_box(project, clip)
        if box is None or _area(box) <= 0:
            continue
        for at in _burned_times(clip):
            if changed is not None and not any(start <= at < end for start, end in changed):
                continue
            share = max((_intersection(box, other) / min(_area(box), _area(other))
                         for other in _burned_boxes(ctx, project, at)), default=0.0)
            if share > limit:
                yield Finding(rule.id, f"burned:{clip.id}", f"The {role.replace('_', ' ')} at {_clock(at)} "
                              f"covers text in the picture ({WHY['burned_text']}).", at, rule.kind)
                break


def _burned_fix(project, clip, rule, ctx, placed: dict, zones):
    """graphic.update / clip.transform moving a caption or title off the text in the picture to the nearest
    clear place (free_spot: also clear of the other graphics and faces, out of a Short's button areas); None when
    there is no such place, its position is animated or the text cannot be looked at."""
    if ctx.get("burned_text") is None:
        return None
    own = placed.get(clip.id) or _plain_box(project, clip)
    if own is None:
        return None
    obstacles = [box for at in _burned_times(clip) for box in _burned_boxes(ctx, project, at)]
    _box, others = _scene(project, clip, ctx.get("vision"), placed)
    spot = free_spot(project, own, obstacles + others, zones=zones)
    if spot is None:
        return None
    step = _move_graphic(project, clip, spot[0] - own[0], spot[1] - own[1],
                         f"Rule '{rule.name}': moved off the text in the picture to the nearest clear place.",
                         rule.id)
    if step is not None:
        placed[clip.id] = (spot[0], spot[1], own[2], own[3])
    return step


# ----------------------------------------------------------------------------- look-away cuts (plan v2 B5, 6.4 row 12)
LOOK_NEAR_MS = 120     # The frame just before an out-point / just after an in-point.
LOOK_MOMENT_MS = 700   # A moment before an out-point (after an in-point): a face there and none at the cut = turned.
LOOK_MOVES_MS = (300, 400, 500, 600, 700, 800, 900, 1000)   # How far the fix may move a cut, nearest first.
NO_FACE_POSES = "the speaker's face was not looked at (no frames, or no face model, here)."


def face_turn(row) -> tuple[float, float] | None:
    """(turn, nod) of a detected face from its landmarks - a YuNet row: x, y, w, h, right eye, left eye, nose, right
    and left mouth corner (x, y each), score. ``turn``: the nose's offset from the middle between the eyes as a share
    of the face's width (0 facing the camera, about 0.15 at 30 degrees to a side). ``nod``: where the nose sits from
    the eyes' line (0) to the mouth's (1) - about 0.5 facing the camera, more looking down, less looking up; 1 when
    eyes and mouth almost meet (the head bowed far). None without landmarks."""
    values = [float(value) for value in row]
    if len(values) < 14 or values[2] <= 0:
        return None
    _x, _y, width, height, rex, rey, lex, ley, nose_x, nose_y, _rmx, rmy, _lmx, lmy = values[:14]
    eye_x, eye_y = (rex + lex) / 2, (rey + ley) / 2
    span = (rmy + lmy) / 2 - eye_y
    nod = (nose_y - eye_y) / span if span > 0.05 * height else 1.0
    return (nose_x - eye_x) / width, nod


def _turned(row, rule) -> bool | None:
    """Whether a face looks away from the camera (face_turn beyond the rule's limits); None when not known."""
    pose = face_turn(row)
    if pose is None:
        return None
    turn, nod = pose
    return (abs(turn) > float(rule.action.get("max_turn", 0.12))
            or not float(rule.action.get("nod_low", 0.2)) <= nod <= float(rule.action.get("nod_high", 0.75)))


def _largest_face(rows):
    return max(rows, key=lambda row: float(row[2]) * float(row[3])) if rows else None


def _gaze(near_rows, moment_rows, rule) -> str | None:
    """"away" or "camera" at a cut from the faces just beside it (and a moment further in); None when not known: no
    frame, a face without landmarks, or no face at all (nobody to look away)."""
    if near_rows is None:
        return None
    face = _largest_face(near_rows)
    if face is None:
        return "away" if moment_rows else None   # A face a moment before and none at the cut: he turned away.
    turned = _turned(face, rule)
    return None if turned is None else "away" if turned else "camera"


def _look_times(side: str, edge: int, first: int, last: int) -> tuple[int, int]:
    """The source times looked at beside a cut: just inside it and a moment further in (within first..last)."""
    if side == "out":
        return max(first, edge - LOOK_NEAR_MS), max(first, edge - LOOK_MOMENT_MS)
    return min(last, edge + LOOK_NEAR_MS), min(last, edge + LOOK_MOMENT_MS)


def _covered(project, clip, at_ms: int) -> bool:
    """Whether another picture (another file, on a higher video track) shows over the speaker at a cut."""
    order = {track.id: index for index, track in enumerate(project.tracks)}
    tracks, sources = _tracks(project), _sources(project)
    for other in project.clips:
        track, source = tracks.get(other.track_id), sources.get(other.source_id)
        if (other.id == clip.id or other.is_group or not getattr(other, "enabled", True) or track is None
                or track.kind != "Video" or getattr(track, "hidden", False) or source is None
                or source.media_type not in ("Video", "Image") or other.source_id == clip.source_id):
            continue
        if order.get(other.track_id, 0) > order.get(clip.track_id, 0) and other.start_ms <= at_ms < other.end_ms:
            return True
    return False


def _talk_cuts(project) -> list[tuple]:
    """(clip, source, side, source edge, timeline time) of every cut of a speaking video clip (its file has a
    transcript) the viewer sees - one per timeline cut (a two-speaker stack shows the same cut twice)."""
    sources, tracks, found, done = _sources(project), _tracks(project), [], set()
    for clip in sorted(project.clips, key=lambda item: (item.start_ms, item.id)):
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        if (clip.is_group or not getattr(clip, "enabled", True) or source is None or track is None
                or track.kind != "Video" or getattr(track, "hidden", False) or source.media_type != "Video"
                or not source.transcript_words):
            continue
        for side, edge in _edges(project, clip, source):
            at = clip.end_ms if side == "out" else clip.start_ms
            if (source.id, side, at) in done or _covered(project, clip, at - 1 if side == "out" else at):
                continue
            done.add((source.id, side, at))
            found.append((clip, source, side, edge, at))
    return found


def _look_move(project, clip, source, side: str, edge: int, rule, ctx) -> int | None:
    """The nearest source point 0.3-1 s from a look-away cut where the speaker looks at the camera, the moved part
    holding no word and no part of a quotation or protected range (so what is said stays exactly the same) and the
    new point keeping ``handle_ms`` from the speech; None when there is none."""
    find = ctx.get("face_poses")
    if find is None or _speed(clip) != 1.0:
        return None
    words = sorted((int(item[0]), int(item[1])) for item in source.transcript_words or [] if len(item) >= 2)
    quotes = quotations(source)
    handle = int(rule.action.get("handle_ms", 150))
    clip_out, partner = clip.in_ms + clip.duration_ms, _partner(project, clip, side)
    candidates = []
    for distance in LOOK_MOVES_MS:
        for point in (edge - distance, edge + distance):
            if side == "out" and (point <= clip.in_ms + 100 or point > source.duration_ms - 40
                                  or (partner is not None and point >= partner.in_ms)):
                continue
            if side == "in" and (point < getattr(source, "source_in_ms", 0) or point >= clip_out - 100
                                 or (partner is not None and point <= partner.in_ms + partner.duration_ms)):
                continue
            low, high = min(point, edge), max(point, edge)
            if any(start < high and end > low for start, end in list(words) + list(quotes)):
                continue
            if _point_ok(words, side, point, handle, quotes):
                candidates.append(point)
    if not candidates:
        return None
    near = {point: _look_times(side, point, clip.in_ms if side == "out" else 0,
                               source.duration_ms if side == "out" else clip_out - 1)[0] for point in candidates}
    seen = find(source, sorted(set(near.values()))) or {}
    for point in candidates:
        face = _largest_face(seen.get(near[point]) or [])
        if face is not None and _turned(face, rule) is False:
            return point
    return None


def _check_look_away(project, rule, ctx):
    """A cut in a talk that starts or ends with the speaker looking away from the camera: the face just beside the
    cut turned (face_turn beyond the rule's limits) or gone while it showed a moment before. ctx["face_poses"]
    (source, [source ms]) -> {ms: face rows with landmarks} comes from vision (vision.pose_finder) only when it could
    look at frames; the finding names the fix (_look_move) when there is one."""
    find = (ctx or {}).get("face_poses")
    if find is None:
        _note(ctx, f"'{rule.name}' was not checked: {NO_FACE_POSES}")
        return
    changed = ctx.get("changed")
    cuts = [item for item in _talk_cuts(project)
            if changed is None or any(start - 100 <= item[4] <= end + 100 for start, end in changed)]
    wanted: dict[str, tuple] = {}
    for clip, source, side, edge, _at in cuts:
        wanted.setdefault(source.id, (source, set()))[1].update(
            _look_times(side, edge, clip.in_ms, clip.in_ms + clip.duration_ms - 1))
    seen = {source_id: find(source, sorted(times)) or {} for source_id, (source, times) in wanted.items()}
    for clip, source, side, edge, at in cuts:
        near, moment = _look_times(side, edge, clip.in_ms, clip.in_ms + clip.duration_ms - 1)
        if _gaze(seen[source.id].get(near), seen[source.id].get(moment), rule) != "away":
            continue
        move = _look_move(project, clip, source, side, edge, rule, ctx)
        advice = (f" Move the cut {abs(move - edge) / 1000:.1f} s {'later' if move > edge else 'earlier'}, to where "
                  "the speaker looks at the camera." if move is not None else
                  " No place 0.3-1 s away shows the speaker looking at the camera without cutting into a word or a "
                  "protected range; check this cut by eye.")
        verb = "ends" if side == "out" else "starts"
        yield Finding(rule.id, f"look:{clip.id}:{side}", f"The cut at {_clock(at)} {verb} with the speaker looking "
                      f"away ({WHY['look_away']}).{advice}", at, rule.kind)


def _look_fixes(project, looks: list, ctx) -> list[dict]:
    """clip.ripple_trim steps moving look-away cuts (_look_move): one step per clip, both its ends when both
    look away."""
    sides: dict[str, dict] = {}
    for clip_id, side, rule in looks:
        sides.setdefault(clip_id, {})[side] = rule
    clips, sources, steps = {clip.id: clip for clip in project.clips}, _sources(project), []
    for clip_id, wanted in sides.items():
        clip = clips.get(clip_id)
        source = sources.get(clip.source_id) if clip is not None else None
        if source is None:
            continue
        new_in, new_out, rule = clip.in_ms, clip.in_ms + clip.duration_ms, None
        for side, side_rule in sorted(wanted.items()):
            edge = clip.in_ms if side == "in" else clip.in_ms + clip.duration_ms
            point = _look_move(project, clip, source, side, edge, side_rule, ctx)
            if point is None:
                continue
            rule = side_rule
            if side == "in":
                new_in = point
            else:
                new_out = point
        if rule is None or new_out - new_in < 200:
            continue
        steps.append({"cmd": "clip.ripple_trim", "args": {"clip_id": clip_id, "new_in": int(new_in),
                                                          "new_out": int(new_out)},
                      "reason": f"Rule '{rule.name}': the cut moves to where the speaker looks at the camera "
                                f"({WHY['look_away']}).", "rule_id": rule.id})
    return steps


CHECKS = {
    "caption_lines": _check_caption_lines, "caption_reading_speed": _check_reading_speed,
    "caption_duration": _check_caption_duration, "caption_cut_gap": _check_caption_cut_gap,
    "caption_breaks": _check_caption_breaks, "honorifics": _check_honorifics, "cut_inside_word": _check_cut_inside_word,
    "linked_in_sync": _check_linked_in_sync, "shorts_hook": _check_shorts_hook, "safe_zones": _check_safe_zones,
    "protected_cut": _check_protected_cut, "protected_zoom": _check_protected_zoom,
    "protected_music": _check_protected_music, "audio_fades": _check_audio_fades, "brand_kit": _check_brand_kit,
    "loudness": _check_loudness, "faces": _check_faces, "black_under_title": _check_black_under_title,
    "overlapping_graphics": _check_overlapping_graphics, "music_over_speech": _check_music_over_speech,
    "quote_cut": _check_quote_cut, "short_ending": _check_short_ending, "meaning_cut": _check_meaning_cut,
    "citation_whole": _check_citation_whole,
    "title_hold": _check_title_hold, "text_size": _check_text_size, "safe_margins": _check_safe_margins,
    "text_contrast": _check_text_contrast, "burned_text": _check_burned_text, "look_away": _check_look_away,
    **craft_checks.CHECKS,
}
READABILITY_KEYS = {"caption_duration": "short", "caption_reading_speed": "cps", "title_hold": "hold",
                    "text_size": "size", "safe_margins": "margin", "text_contrast": "contrast"}
# Checks that judge a single step (the validator); procedures and measurements are judged on the finished plan.
STEP_KINDS = ("limit", "threshold")
EXPENSIVE = ("loudness", "music_over_speech", "look_away")  # look_away reads frames.


def _clock(ms: int) -> str:
    seconds = max(0, int(ms)) / 1000
    return f"{int(seconds // 60):02d}:{seconds % 60:05.2f}"


def findings(project, rules: list[Rule], ctx: dict | None = None, *, kinds=None, cheap_only: bool = False) -> list[Finding]:
    """Every finding of the active rules (optionally only some kinds; cheap_only skips measurements). The craft
    checks share one reading of the timeline per call (craft_checks.facts_scope)."""
    result = []
    with craft_checks.facts_scope():
        for rule in rules:
            check = CHECKS.get(rule.action.get("check", ""))
            if check is None or not rule.active or (kinds and rule.kind not in kinds):
                continue
            if cheap_only and rule.action.get("check") in EXPENSIVE:
                continue
            aspect = rule.condition.get("aspect")
            if aspect and aspect != ("vertical" if _vertical(project) else "landscape"):
                continue
            try:
                result.extend(check(project, rule, ctx or {}))
            except Exception as error:  # noqa: BLE001 - a broken check is a finding of its own, never a crash
                result.append(Finding(rule.id, f"error:{rule.id}", f"The check of '{rule.name}' failed: {error}", 0,
                                      "procedure"))
    return result


# ----------------------------------------------------------------------------- the critic's own fixes (Phase B)
def button_zones(project, rules) -> list:
    """The platform's button areas of a vertical video as canvas boxes (the safe-zone rule's values); none for a
    landscape one."""
    if not _vertical(project):
        return []
    rule = next((item for item in rules if item.active and item.action.get("check") == "safe_zones"), None)
    action = rule.action if rule is not None else {}
    width, height = float(project.width), float(project.height)
    bottom = height * (1 - float(action.get("bottom", 0.20)))
    right = width * (1 - float(action.get("right", 0.12)))
    right_from = height * float(action.get("right_from", 0.30))
    return [(0.0, bottom, width, height - bottom), (right, right_from, width - right, height - right_from)]


def _grid(low: float, high: float, step: float, keep: float) -> list[float]:
    if high < low:
        return []
    values = {min(max(keep, low), high), high}
    value = low
    while value <= high:
        values.add(value)
        value += step
    return sorted(values)


def free_spot(project, box, obstacles, *, zones=(), top_third: bool = False, clearance: float | None = None):
    """(x, y) of the nearest place for a box of the same size that keeps ``clearance`` (2 % of the height) from
    every obstacle box, stays out of ``zones`` and inside the picture's edges; with ``top_third`` the places inside
    the top third of the picture come first (a caption moved off a face). None when there is no such place."""
    width, height = float(project.width), float(project.height)
    x, y, w, h = map(float, box[:4])
    pad = 0.02 * height if clearance is None else float(clearance)
    edge = 0.03 * min(width, height)
    step = max(4.0, height / 80)
    best = None
    for top in _grid(edge, height - edge - h, step, y):
        for left in _grid(edge, width - edge - w, step, x):
            grown = (left - pad, top - pad, w + 2 * pad, h + 2 * pad)
            if any(_intersection(grown, item) > 0 for item in obstacles) \
                    or any(_intersection((left, top, w, h), zone) > 0 for zone in zones):
                continue
            rank = (0 if not top_third or top + h <= height / 3 + 1 else 1, abs(left - x) + abs(top - y))
            if best is None or rank < best[0]:
                best = (rank, left, top)
    return None if best is None else (round(best[1], 1), round(best[2], 1))


def _plain_box(project, clip):
    """The canvas box of a text or shape graphic drawn where its own fields say (no Transform moving it)."""
    source = _sources(project).get(clip.source_id)
    graphic = getattr(source, "graphic", None)
    if graphic is None or graphic.kind == "composition" or not _unmoved(clip):
        return None
    return (float(graphic.x), float(graphic.y), float(graphic.width), float(graphic.height))


def _unmoved(clip) -> bool:
    for effect in clip.effects:
        if not effect.enabled or effect.kind != "transform":
            continue
        params = effect.params
        if any(effect.keyframes.get(name) for name in ("x", "y", "scale", "rotation", "anchor_x", "anchor_y")) \
                or float(params.get("x", 0)) or float(params.get("y", 0)) \
                or float(params.get("scale", 1)) != 1 or float(params.get("rotation", 0)):
            return False
    return True


def _scene(project, clip, seen, placed: dict, hands=None):
    """(the clip's box, the boxes it must keep clear of) while it shows: vision's boxes on the sampled frames
    inside it (faces and the other graphics, where this round moved them already; the hands' areas too for a card,
    ``hands`` the check's ctx), else the other plain graphics shown at the same time."""
    own, obstacles = placed.get(clip.id), []
    times = [at for at in _times(seen) if clip.start_ms <= at < clip.end_ms] if seen is not None else []
    for at in times:
        for clip_id, box, _role in _graphics_at(seen, at):
            if clip_id == clip.id:
                own = own or box
            else:
                obstacles.append(placed.get(clip_id, box))
        obstacles += _faces_at(seen, at)
        if hands is not None:
            obstacles += _hands_at(seen, at, hands, project)
    if not times:
        for other, _graphic, _role in _text_clips(project):
            if other.id != clip.id and other.start_ms < clip.end_ms and other.end_ms > clip.start_ms:
                box = placed.get(other.id) or _plain_box(project, other)
                if box is not None:
                    obstacles.append(box)
    own = own or _plain_box(project, clip)
    return own, obstacles


def _move_graphic(project, clip, dx: float, dy: float, reason: str, rule_id: str, *, fields: bool = False):
    """The step that moves a graphic by (dx, dy) canvas pixels: graphic.update (a plain text, shape or picture
    graphic's x / y) or clip.transform (a composition, or a graphic its Transform moves); None when its position
    is animated."""
    source = _sources(project).get(clip.source_id)
    graphic = getattr(source, "graphic", None)
    if graphic is None:
        return None
    if graphic.kind != "composition" and (fields or _unmoved(clip)):
        data = asdict(graphic)
        data["x"], data["y"] = round(graphic.x + dx, 1), round(graphic.y + dy, 1)
        return {"cmd": "graphic.update", "args": {"clip_id": clip.id, "graphic": data}, "reason": reason,
                "rule_id": rule_id}
    effect = next((item for item in clip.effects if item.enabled and item.kind == "transform"), None)
    if effect is not None and (effect.keyframes.get("x") or effect.keyframes.get("y")):
        return None
    base_x = float(effect.params.get("x", 0.0)) if effect is not None else 0.0
    base_y = float(effect.params.get("y", 0.0)) if effect is not None else 0.0
    return {"cmd": "clip.transform", "args": {"clip_id": clip.id, "values": {"x": round(base_x + dx, 1),
                                                                             "y": round(base_y + dy, 1)}},
            "reason": reason, "rule_id": rule_id}


def _place(project, clip, rule, seen, placed, zones, why: str, *, box=None, top_third=False, fields=False,
           hands=None):
    """The step moving a graphic to free_spot (or None), its new box remembered in ``placed`` for the next ones;
    ``fields`` moves a text graphic's own x / y from ``box`` (what the safe-zone check reads); ``hands`` (the check's
    ctx): a card keeps off the speaker's hands too."""
    own, obstacles = _scene(project, clip, seen, placed, hands)
    own = box if (fields and box is not None) or own is None else own
    if own is None:
        return None
    spot = free_spot(project, own, obstacles, zones=zones, top_third=top_third)
    if spot is None:
        return None
    step = _move_graphic(project, clip, spot[0] - own[0], spot[1] - own[1], f"Rule '{rule.name}': {why}", rule.id,
                         fields=fields)
    if step is not None:
        placed[clip.id] = (spot[0], spot[1], own[2], own[3])
    return step


def _black_fix(project, clip, rule, ctx):
    """clip.move to the first time after the title's start where the picture under it is not black - vision's
    first bright frame, else (beyond its 10 s, or another clip is there) the cuts, the ends of the clips in the way
    and every second up to 30 s, measured with ctx["frame_luma"] - on its own track without covering another clip;
    None when there is none."""
    ctx = ctx or {}
    neighbours = [other for other in project.clips if other.track_id == clip.track_id and other.id != clip.id]

    def free(at):
        return not any(other.start_ms < at + clip.duration_ms and other.end_ms > at for other in neighbours)

    def step(at):
        return {"cmd": "clip.move", "args": {"clip_id": clip.id, "start_ms": int(at)},
                "reason": f"Rule '{rule.name}': the title starts with the first picture after the black "
                          f"({_clock(at)}).", "rule_id": rule.id}
    bright = _black_records(ctx.get("vision")).get(clip.id, {}).get("first_bright_ms")
    if bright is not None and int(bright) > clip.start_ms and free(int(bright)):
        return step(bright)
    measure = ctx.get("frame_luma")
    if measure is None:
        return None
    end = project.duration_ms
    times = {cut for cut in _cuts(project) if clip.start_ms < cut < end}
    times |= {other.end_ms for other in neighbours if clip.start_ms < other.end_ms < end}
    times |= set(range(clip.start_ms + 1000, min(end, clip.start_ms + 30000), 1000))
    for at in sorted(times):
        if free(at):
            value = measure(project, at + 40)
            if value is not None and float(value) >= BLACK_LUMA:
                return step(at)
    return None


def _point_ok(words, side: str, point: float, handle: int, quotes) -> bool:
    """Whether an in- or out-point touches no word and no quotation and leaves ``handle`` beside the speech kept
    (the last word before an out-point, the first word after an in-point)."""
    if any(start + 20 < point < end - 20 for start, end in list(quotes) + list(words)):
        return False
    if side == "out":
        before = [end for start, end in words if start < point]
        return not before or point - max(before) >= handle - 20
    after = [start for start, end in words if end > point]
    return not after or min(after) - point >= handle - 20


def _cut_points(words, side: str, near: int, handle: int, quotes, low: int, high: int) -> list[int]:
    """Candidate in- or out-points within 30 s of ``near``: the handle after and before each word, and ``near``
    itself when it is fine already."""
    import bisect
    starts = [start for start, _end in words]
    nearby = words[max(0, bisect.bisect_left(starts, near - 40000) - 1):bisect.bisect_right(starts, near + 40000) + 1]
    points = {int(near)} | {int(end + handle) for _start, end in nearby} | {int(start - handle) for start, _e in nearby}
    return sorted(point for point in points if low <= point <= high and abs(point - near) <= 30000
                  and _point_ok(nearby, side, point, handle, quotes))


def _ends(quotes, point) -> list[int]:
    """The end of the quotation a point lies inside (an out-point there moves after it: the rest comes back)."""
    return [end for start, end in quotes if start + 20 < point < end - 20]


def _starts(quotes, point) -> list[int]:
    """The start of the quotation a point lies inside (an in-point there moves before it)."""
    return [start for start, end in quotes if start + 20 < point < end - 20]


def _stronger(*rules):
    """Of the rules behind one cut, the quotation's (it restores more) or the first."""
    present = [rule for rule in rules if rule is not None]
    return next((rule for rule in present if rule.action.get("check") == "quote_cut"), present[0] if present else None)


def _edge_fixes(project, problems: dict, rules) -> list[dict]:
    """clip.ripple_trim steps for {clip id: {side: rule}}: a cut inside a word moves to the nearest gap between
    words, the cut part of a quotation comes back. A cut between two pieces of one source (an extract's range)
    moves as a whole: its out-point after a word, its in-point before one, the range never across a quotation."""
    sources, by_clip = _sources(project), {clip.id: clip for clip in project.clips}
    word_rule = next((rule for rule in rules if rule.active and rule.action.get("check") == "cut_inside_word"), None)
    handle = int(word_rule.action.get("handle_ms", 150)) if word_rule is not None else 150
    changes: dict[str, dict] = {}
    done = set()
    for clip_id, sides in sorted(problems.items()):
        clip = by_clip.get(clip_id)
        source = sources.get(clip.source_id) if clip is not None else None
        if source is None or _speed(clip) != 1.0:
            continue
        words = sorted((int(item[0]), int(item[1])) for item in source.transcript_words or [] if len(item) >= 2)
        quotes = quotations(source)
        for side in sorted(sides):
            if (clip_id, side) in done:
                continue
            partner = _partner(project, clip, side)
            if partner is not None:
                left, right = (clip, partner) if side == "out" else (partner, clip)
                done |= {(left.id, "out"), (right.id, "in")}
                rule = _stronger(problems.get(left.id, {}).get("out"), problems.get(right.id, {}).get("in"))
                x, y = left.in_ms + left.duration_ms, right.in_ms
                outs = _cut_points(words, "out", x, handle, quotes, max([left.in_ms + 100] + _ends(quotes, x)),
                                   source.duration_ms)
                ins = _cut_points(words, "in", y, handle, quotes, 0,
                                  min([right.in_ms + right.duration_ms - 100] + _starts(quotes, y)))
                pairs = [(a, b) for a in outs for b in ins if a < b]  # Each end clear of words and quotations.
                if pairs:
                    a, b = min(pairs, key=lambda pair: (abs(pair[0] - x) + abs(pair[1] - y), pair))
                    if a != x:
                        changes.setdefault(left.id, {})["out"] = (a, rule)
                    if b != y:
                        changes.setdefault(right.id, {})["in"] = (b, rule)
                continue
            done.add((clip_id, side))
            out_now = clip.in_ms + clip.duration_ms
            now = out_now if side == "out" else clip.in_ms
            low, high = (clip.in_ms + 100, source.duration_ms) if side == "out" else (0, out_now - 100)
            low, high = (max([low] + _ends(quotes, now)), min([high] + _starts(quotes, now)))
            points = [point for point in _cut_points(words, side, now, handle, quotes, low, high) if point != now]
            if points:
                changes.setdefault(clip_id, {})[side] = (min(points, key=lambda point: (abs(point - now), point)),
                                                         sides[side])
    steps = []
    for clip_id, sides in changes.items():
        clip = by_clip[clip_id]
        new_in = sides["in"][0] if "in" in sides else clip.in_ms
        new_out = sides["out"][0] if "out" in sides else clip.in_ms + clip.duration_ms
        rule = _stronger(*(item[1] for item in sides.values()))
        why = ("the cut part of the quotation comes back" if rule.action.get("check") == "quote_cut"
               else "the cut moves to the nearest gap between words")
        at = clip.end_ms if "out" in sides else clip.start_ms
        steps.append({"cmd": "clip.ripple_trim", "args": {"clip_id": clip_id, "new_in": int(new_in),
                                                          "new_out": int(new_out)},
                      "reason": f"Rule '{rule.name}': {why} (the cut at {_clock(at)}).", "rule_id": rule.id})
    return steps


def _partner(project, clip, side: str):
    """The other piece of the same source across a cut on the same track (an extract left them side by side): the
    clip right after an out-point or right before an in-point, cut from a LATER (or earlier) source time."""
    for other in project.clips:
        if (other.id == clip.id or other.track_id != clip.track_id or other.source_id != clip.source_id
                or other.is_group or _speed(other) != 1.0):
            continue
        if side == "out" and other.start_ms == clip.end_ms and other.in_ms > clip.in_ms + clip.duration_ms:
            return other
        if side == "in" and other.end_ms == clip.start_ms and other.in_ms + other.duration_ms < clip.in_ms:
            return other
    return None


def _music_fixes(project, keys: dict, rules, ctx, ducking: dict) -> list[dict]:
    """For each music clip too loud against the speech: ducking under the speech track (the mixer's sidechain,
    ratio 6) when that alone brings it ``min_db`` under, else its gain down by the difference + 10 dB."""
    pairs = music_levels(project, {**(ctx or {}), "changed": None}) or []
    tracks, steps = _tracks(project), []
    for music_id, rule in keys.items():
        mine = [pair for pair in pairs if pair["music"].id == music_id]
        if not mine:
            continue
        margin = float(rule.action.get("min_db", 6.0))
        clip = mine[0]["music"]
        voices = {pair["speech"].track_id for pair in mine}
        track = tracks[clip.track_id]
        if len(voices) == 1 and not track.duck_ratio and all(
                pair["raw_db"] - max(0.0, pair["speech_db"] - DUCK_THRESHOLD_DB) * (1 - 1 / 6.0)
                <= pair["speech_db"] - margin - 1 for pair in mine):
            ducking.setdefault(track.id, {"cmd": "track.state", "args": {"track_id": track.id,
                                                                         "duck_under": next(iter(voices)),
                                                                         "duck_ratio": 6.0},
                                          "reason": f"Rule '{rule.name}': the music goes down while someone speaks.",
                                          "rule_id": rule.id})
            continue
        worst = max(pair["music_db"] - pair["speech_db"] for pair in mine)
        gain = max(-60.0, min(24.0, clip.audio_gain_db - (worst + 10.0)))
        steps.append({"cmd": "audio.clip", "args": {"clip_id": clip.id, "gain_db": round(gain, 1)},
                      "reason": f"Rule '{rule.name}': the music at {_clock(clip.start_ms)} goes "
                                f"{clip.audio_gain_db - gain:.0f} dB down, 10 dB under the speech.",
                      "rule_id": rule.id})
    return steps


def _after_on_track(project, clip) -> int:
    """Where the clip may end at the latest: the next clip's start on its track, or the sequence's end."""
    starts = [other.start_ms for other in project.clips
              if other.track_id == clip.track_id and other.id != clip.id and other.start_ms >= clip.end_ms]
    return min(starts + [int(project.duration_ms)])


def _needed_ms(graphic, rule, check: str) -> int:
    """How long a text must show for the rule: the caption minimum, the reading time, or a title's hold plus
    its reading time."""
    cps = float(rule.action.get("max_cps", 17.0))
    if check == "caption_duration":
        return int(rule.action.get("min_ms", 700))
    if check == "caption_reading_speed":
        return caption_reading_ms(graphic.text, rule)
    return int(rule.action.get("min_ms", 1500)) + reading_ms(graphic.text, cps)


def _lengthen_fix(project, clip, needed_ms: int, rule, why: str, shown_ms: int | None = None):
    """clip.trim that lengthens a text clip so the text shows ``needed_ms`` into the free time after it on its
    track (never over the next clip nor past the sequence's end); None when there is not enough room. ``shown_ms``:
    how long the text shows now when ``clip`` is the last piece of a longer showing (_text_runs)."""
    shown = clip.duration_ms if shown_ms is None else int(shown_ms)
    if clip.is_group or float(getattr(clip, "speed", 1.0) or 1.0) != 1.0 or needed_ms <= shown:
        return None
    length = clip.duration_ms + int(needed_ms) - shown
    if clip.start_ms + length > _after_on_track(project, clip):
        return None
    return {"cmd": "clip.trim", "args": {"clip_id": clip.id, "in_ms": int(clip.in_ms),
                                         "out_ms": int(clip.in_ms) + length},
            "reason": f"Rule '{rule.name}': lengthened into the gap after it to {needed_ms / 1000:.2f} s ({why}).",
            "rule_id": rule.id}


def _size_change(project, graphic, rule):
    """font_size / height that bring the text to the rule's minimum at 1080p, when the box can grow in the frame."""
    font = float(rule.action.get("min_px", 28)) * float(project.height) / 1080.0
    if float(graphic.font_size) >= font:
        return None
    height = max(float(graphic.height), round(font * 1.4, 1))
    if float(graphic.y) + height > float(project.height) + 1:
        return None
    return {"font_size": round(font, 1), "height": round(height, 1)}


def _margin_change(project, box, rule):
    """x / y that move the box inside the safe margin by the least amount; None when it does not fit."""
    mx, my = _margin_box(project, rule)
    width, height = float(project.width), float(project.height)
    x, y, w, h = box
    if w > width - 2 * mx + 1 or h > height - 2 * my + 1:
        return None
    nx, ny = min(max(x, mx), width - mx - w), min(max(y, my), height - my - h)
    if abs(nx - x) < 0.5 and abs(ny - y) < 0.5:
        return None
    return {"x": round(nx, 1), "y": round(ny, 1)}


def _contrast_change(project, graphic, rule):
    """An outline (black or white, whichever contrasts more with the text) for text without a background box;
    None when the text has a box (its colour is a design choice) or no outline colour reaches the ratio."""
    if graphic.background:
        return None
    minimum = float(rule.action.get("min_ratio", 4.5))
    outline = max(("#000000", "#ffffff"), key=lambda colour: contrast_ratio(graphic.color, colour))
    if contrast_ratio(graphic.color, outline) < minimum:
        return None
    width = max(float(graphic.stroke_width or 0), round(OUTLINE_SHARE * float(project.height), 1))
    return {"stroke_color": outline, "stroke_width": width}


def _readability_fixes(project, wanted: dict, placed: dict, addressable=None) -> tuple[list[dict], list[dict]]:
    """(clip.trim steps, graphic.update steps) for the readability findings ``wanted`` = {clip_id: [(check, rule)]}:
    one graphic.update per clip (size, then margin on the grown box, then contrast; on top of a placement this
    round) and one lengthening to the longest need. A cut title's hold is its showing's (_text_runs: lengthened at
    its last piece) and a change of its look goes to every piece that shares the look (_text_looks), as far as
    ``addressable`` (the ids a step after the plan can name; None: all) reaches."""
    sources = _sources(project)
    runs = {pieces[0][0].id: [clip for clip, _graphic in pieces] for pieces, _role in _text_runs(project)}
    looks = {clips[0].id: clips for clips, _graphic, _role in _text_looks(project)}
    order = {"text_size": 0, "safe_margins": 1, "text_contrast": 2}
    lengthen, updates = [], []
    for clip_id, items in wanted.items():
        clip = next((item for item in project.clips if item.id == clip_id), None)
        graphic = getattr(sources.get(clip.source_id), "graphic", None) if clip is not None else None
        if clip is None or graphic is None or graphic.kind != "text":
            continue
        changes, reasons, rule_ids = {}, [], []
        x, y = placed[clip_id][:2] if clip_id in placed else (float(graphic.x), float(graphic.y))
        box = [x, y, float(graphic.width), float(graphic.height)]
        longest = None
        for check, rule in sorted(items, key=lambda item: order.get(item[0], 9)):
            change = None
            if check in ("caption_duration", "caption_reading_speed", "title_hold"):
                needed = _needed_ms(graphic, rule, check)
                why = WHY["caption_duration" if check == "caption_duration" else
                          "reading_speed" if check == "caption_reading_speed" else "title_hold"]
                if longest is None or needed > longest[0]:
                    longest = (needed, rule, why, check)
                continue
            if check == "text_size":
                change = _size_change(project, graphic, rule)
                if change:
                    box[3] = change["height"]
                    reasons.append(f"Rule '{rule.name}': the font enlarged to {change['font_size']:g} px "
                                   f"({WHY['text_size']}).")
            elif check == "safe_margins":
                change = _margin_change(project, box, rule)
                if change:
                    box[0], box[1] = change["x"], change["y"]
                    reasons.append(f"Rule '{rule.name}': moved inside the safe margin ({WHY['safe_margins']}).")
            elif check == "text_contrast":
                change = _contrast_change(project, graphic, rule)
                if change:
                    reasons.append(f"Rule '{rule.name}': a {('black' if change['stroke_color'] == '#000000' else 'white')} "
                                   f"outline added ({WHY['text_contrast']}).")
            if change:
                changes.update(change)
                rule_ids.append(rule.id)
        if longest is not None:
            pieces = runs.get(clip_id, [clip])
            if longest[3] == "title_hold":  # The showing's last piece grows; a caption is judged on its own.
                step = _lengthen_fix(project, pieces[-1], longest[0], longest[1], longest[2],
                                     shown_ms=pieces[-1].end_ms - pieces[0].start_ms)
            else:
                step = _lengthen_fix(project, clip, longest[0], longest[1], longest[2])
                if step is None and longest[3] == "caption_reading_speed":
                    # No room for the comfortable reading time: just under the "too fast" limit, when that fits.
                    step = _lengthen_fix(project, clip, caption_reading_ms(graphic.text, longest[1], least=True),
                                         longest[1], longest[2])
            if step is not None:
                lengthen.append(step)
        if changes:
            pieces = [clip] + [piece for piece in looks.get(clip_id, [clip])[1:]
                               if addressable is None or piece.id in addressable]
            for piece in pieces:
                own = getattr(sources.get(piece.source_id), "graphic", None) or graphic
                data = asdict(own)
                if piece.id in placed:
                    data["x"], data["y"] = round(placed[piece.id][0], 1), round(placed[piece.id][1], 1)
                data.update(changes)
                updates.append({"cmd": "graphic.update", "args": {"clip_id": piece.id, "graphic": data},
                                "reason": " ".join(reasons), "rule_id": rule_ids[0]})
    return lengthen, updates


def fixes(project, found: list[Finding], rules: list[Rule], ctx: dict | None = None) -> list[dict]:
    """Steps Cutroom adds by itself for findings it knows how to fix, so they never depend on a model:
    [{"cmd", "args", "reason", "rule_id"}], in the order they run after a plan's own steps - titles moved off black
    (clip.move: timeline times, before anything shifts the timeline), graphics moved off faces, off each other and
    out of a Short's button areas (graphic.update / clip.transform); the Brand Kit's intro (in a Short: after the
    hook), outro and watermark; cuts moved out of words and quotations (clip.ripple_trim: source times); then ONE
    audio.cut_fades step for every audio cut (the intro's and the trims' cuts included); then music ducked under
    the first speech track, and music gains down where ducking is not enough. ``ctx`` is the critic's (what vision
    saw, the frame and sound measurements); without what a fix needs, that finding stays for the review."""
    ctx = ctx or {}
    by_id = {rule.id: rule for rule in rules}
    brand, fades, ducking = [], [], {}
    titles, faces, overlaps, zones_found, edges, music, readable = [], [], [], [], {}, {}, {}
    burned, looks, loudness = [], [], []
    sources = _sources(project)
    speech = [clip.track_id for clip in project.clips
              if sources.get(clip.source_id) is not None and sources[clip.source_id].transcript_words]
    hook = next((rule for rule in rules if rule.active and rule.action.get("check") == "shorts_hook"), None)
    for finding in found:
        rule = by_id.get(finding.rule_id)
        check = rule.action.get("check") if rule is not None else None
        parts = finding.key.split(":")
        if check == "brand_kit" and finding.key.startswith("brand:"):
            part = finding.key.split(":", 1)[1]
            command = {"intro": "brand.insert_intro", "outro": "brand.insert_outro", "watermark": "brand.watermark"}[part]
            args = {"kit": "@brand_kit"}
            reason = f"Rule '{rule.name}': the Brand Kit's {part}."
            if part == "intro" and hook is not None and _vertical(project):
                hook_ms = int(hook.action.get("hook_ms", 3000))
                if project.duration_ms <= hook_ms:
                    continue  # A Short shorter than its hook gets no intro.
                args["at_ms"] = hook_point(project, hook_ms)
                reason += f" It comes after the first {hook_ms / 1000:g} seconds (rule '{hook.name}')."
            brand.append({"cmd": command, "args": args, "reason": reason, "rule_id": rule.id})
        elif check == "audio_fades" and finding.key.startswith("fade:") and not fades:
            fades.append({"cmd": "audio.cut_fades", "args": {"fade_ms": int(rule.action.get("min_fade_ms", 10))},
                          "reason": f"Rule '{rule.name}': a short fade at every audio cut.", "rule_id": rule.id})
        elif check == "audio_fades" and finding.key.startswith("duck:") and speech:
            track_id = finding.key.split(":", 1)[1]
            ducking.setdefault(track_id, {"cmd": "track.state", "args": {"track_id": track_id, "duck_under": speech[0],
                                                                         "duck_ratio": 6.0},
                                          "reason": f"Rule '{rule.name}': the music goes down while someone speaks.",
                                          "rule_id": rule.id})
        elif check == "black_under_title" and parts[0] == "black":
            titles.append((parts[1], rule))
        elif check == "faces" and parts[0] == "face":
            faces.append((parts[1], rule))
        elif check == "overlapping_graphics" and parts[0] == "overlap" and len(parts) == 3:
            overlaps.append((parts[2], rule))
        elif check == "safe_zones" and parts[0] == "zone":
            zones_found.append((parts[1], rule))
        elif check in ("cut_inside_word", "quote_cut") and parts[0] in ("word", "handle", "quote") and len(parts) >= 3:
            sides = edges.setdefault(parts[1], {})
            sides[parts[2]] = _stronger(sides.get(parts[2]), rule)
        elif check == "music_over_speech" and parts[0] == "music":
            music.setdefault(parts[1], rule)
        elif check in READABILITY_KEYS and parts[0] == READABILITY_KEYS[check] and len(parts) == 2:
            readable.setdefault(parts[1], []).append((check, rule))
        elif check == "burned_text" and parts[0] == "burned" and len(parts) == 2:
            burned.append((parts[1], rule))
        elif check == "look_away" and parts[0] == "look" and len(parts) == 3:
            looks.append((parts[1], parts[2], rule))
        elif check == "loudness" and finding.key == "lufs" and not loudness:
            # The whole mix shifted to the target in one step (the natural edits of IMG_7188, 17 Nov 2026: "Vidu
            # could not fix: The mix measures -16.4 LUFS"). The measured value is the finding's own number.
            measured = re.search(r"measures (-?\d+(?:\.\d+)?) LUFS", finding.text)
            if measured:
                target = float(rule.action.get("target_lufs", -14.0))
                loudness.append({"cmd": "audio.normalize_loudness",
                                 "args": {"measured_lufs": float(measured.group(1)), "target_lufs": target},
                                 "reason": f"Rule '{rule.name}': the mix brought to {target:g} LUFS.",
                                 "rule_id": rule.id})
    clips = {clip.id: clip for clip in project.clips}
    moves = [step for clip_id, rule in titles if clip_id in clips
             for step in [_black_fix(project, clips[clip_id], rule, ctx)] if step is not None]
    seen, zones, placed, placements = ctx.get("vision"), button_zones(project, rules), {}, []
    for group, why in ((faces, "moved off the face to the nearest clear place"),
                       (overlaps, "moved off the other graphic to the nearest free place"),
                       (zones_found, "moved out of the platform's button area")):
        for clip_id, rule in group:
            clip = clips.get(clip_id)
            if clip is None or clip_id in placed:
                continue
            zone = group is zones_found
            box = _plain_box(project, clip) if not zone else _fields_box(project, clip)
            caption = _role_of(project, clip, seen) == "caption"
            step = _place(project, clip, rule, seen, placed, zones, why + ".", box=box, fields=zone,
                          top_third=group is faces and caption,
                          hands=ctx if group is faces and not caption else None)
            if step is not None:
                placements.append(step)
    for clip_id, rule in burned:  # Plan v2 B6: off the text burned into the picture.
        if clip_id in clips and clip_id not in placed:
            step = _burned_fix(project, clips[clip_id], rule, ctx, placed, zones)
            if step is not None:
                placements.append(step)
    before = ctx.get("before")
    addressable = None if before is None else {clip.id for clip in before.clips}
    placements = _whole_showings(project, placements, placed, addressable) if placements else placements
    lengthen, readable_steps = (_readability_fixes(project, readable, placed, addressable) if readable
                                else ([], []))
    trims = _edge_fixes(project, edges, rules) if edges else []
    # Plan v2 B5: a look-away cut moves to where the speaker looks at the camera (a cut inside a word moves first).
    trims += _look_fixes(project, [item for item in looks if item[0] not in edges], ctx) if looks else []
    gains = _music_fixes(project, music, rules, ctx, ducking) if music else []
    order = {"brand.insert_intro": 0, "brand.insert_outro": 1, "brand.watermark": 2}
    # Task CRAFT: the odd text in the main font, the opening fade from black taken away - never a text another
    # step above already rewrites (each graphic.update carries the whole graphic, so the later one would win).
    taken = {step["args"].get("clip_id") for step in placements + readable_steps if step["cmd"] == "graphic.update"}
    craft = craft_checks.own_fixes(project, found, by_id, taken)
    return (moves + placements + readable_steps + lengthen + sorted(brand, key=lambda item: order[item["cmd"]])
            + trims + fades + list(ducking.values()) + gains + craft + loudness)


def _whole_showings(project, steps: list[dict], placed: dict, addressable=None) -> list[dict]:
    """A graphic.update that moves one piece of a cut title moves the other pieces that share its look with it
    (_text_looks), so the title does not jump at the cut (vision may have sampled one piece) - the pieces a step
    after the plan can name (``addressable``; None: all): a piece the plan's own cut made has no id yet."""
    runs = {piece.id: clips for clips, _graphic, _role in _text_looks(project) if len(clips) > 1
            for piece in clips}
    if not runs:
        return steps
    moved, result = {step["args"].get("clip_id") for step in steps}, []
    for step in steps:
        result.append(step)
        clip_id = step["args"].get("clip_id")
        if step["cmd"] != "graphic.update" or clip_id not in runs:
            continue
        for piece in runs[clip_id]:
            if piece.id not in moved and (addressable is None or piece.id in addressable):
                moved.add(piece.id)
                result.append({**step, "args": {"clip_id": piece.id, "graphic": deepcopy(step["args"]["graphic"])}})
                if clip_id in placed:
                    placed[piece.id] = placed[clip_id]
    return result


def _fields_box(project, clip):
    graphic = getattr(_sources(project).get(clip.source_id), "graphic", None)
    return None if graphic is None else (float(graphic.x), float(graphic.y), float(graphic.width),
                                         float(graphic.height))


def _role_of(project, clip, seen) -> str:
    """caption / title / lower_third / graphic: as vision saw it, else from the track and the clip's name."""
    for at in _times(seen) if seen is not None else ():
        for clip_id, _box, role in _graphics_at(seen, at):
            if clip_id == clip.id:
                return role
    from brand_kit import graphic_role
    track = _tracks(project).get(clip.track_id)
    source = _sources(project).get(clip.source_id)
    return graphic_role(track.name if track else "", getattr(clip, "label", "") or getattr(source, "name", ""))


def hook_point(project, hook_ms: int, *, search_ms: int = 4000) -> int:
    """Where a Short's brand intro goes: the first cut or caption end at or after the hook (within ``search_ms``),
    so the intro does not split a caption or a shot in two; the hook's end itself when there is none."""
    candidates = [cut for cut in _cuts(project) if hook_ms <= cut <= hook_ms + search_ms]
    candidates += [clip.end_ms for clip, _graphic, _role in _text_clips(project, captions_only=True)
                   if hook_ms <= clip.end_ms <= hook_ms + search_ms]
    return min(candidates) if candidates else hook_ms


def respect_words(ranges: list[tuple[int, int]], words, handle_ms: int, *, minimum_ms: int = 40) -> list[tuple[int, int]]:
    """Source ranges to remove, shrunk so no word is cut and ``handle_ms`` stays beside the speech that is kept
    (the rule "never cut inside a word"): the rules-based planner's pauses come from silence detection, whose
    edges differ from the transcript's word timings by tens of milliseconds."""
    import bisect
    ordered = sorted((int(item[0]), int(item[1])) for item in words or [] if len(item) >= 2)
    starts = [start for start, _end in ordered]
    result = []
    for start, end in ranges:
        # The last word starting before the range's end, back to the first one that reaches into it.
        index = bisect.bisect_left(starts, end + handle_ms) - 1
        while index >= 0 and ordered[index][1] > start - handle_ms:
            word_start, word_end = ordered[index]
            if word_end <= start + (end - start) / 2:
                start = max(start, word_end + handle_ms)   # A word before the middle keeps its tail.
            else:
                end = min(end, word_start - handle_ms)     # A word after the middle keeps its start.
            index -= 1
        if end - start >= minimum_ms:
            result.append((start, end))
    return result


def avoided_commands(rules: list[Rule]) -> dict[str, Rule]:
    return {rule.action["avoid_command"]: rule for rule in rules if rule.active and rule.action.get("avoid_command")}


def added_commands(rules: list[Rule]) -> dict[str, Rule]:
    return {rule.action["add_command"]: rule for rule in rules if rule.active and rule.action.get("add_command")}


__all__ = ["AREAS", "BLACK_LUMA", "CHECKS", "Finding", "HONORIFICS", "KINDS", "PRECEDENCE", "READABILITY_KEYS",
           "Rule", "RuleError", "RuleStore", "SCOPE_TYPES", "SELF_CHECKS", "SOURCES", "STARTER", "STARTER_IDS",
           "STATUSES", "WHY", "added_commands", "avoided_commands", "button_zones", "conflicts", "contrast_ratio",
           "effective", "findings", "fixes", "free_spot", "music_levels", "prompt_text", "quotations", "reading_ms",
           "relative_luminance", "setting", "sound_envelope", "text_backdrop", "validate_rule"]
