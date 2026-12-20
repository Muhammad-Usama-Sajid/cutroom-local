"""The originality guard of the Publishing extension (combined report of 13 November 2026, rank 23; report 06
section 2.2 and "Things Cutroom must NOT do" 1-2). No Qt.

YouTube's reused-content rule and its "inauthentic content" rule (the old "repetitious content") take the money
from the WHOLE channel, not from one video. Clips cut from other scholars' talks are the risk; clips of the owner's
own recordings are safe ("content that primarily features the uploading creator"). This module turns what Cutroom
knows into a score from 0 to 100 with its reasons, and two checks use it (checks.py: ``reused_content`` and
``repetitive``). Both are warnings: they never stop an upload unless the owner turns strict blocking on, and then
"Upload anyway" still accepts them. Nothing here uploads anything.

What it measures:

- ``project_facts(project)`` (UI thread, when a package is prepared; checks.facts_of keeps it as
  ``facts["originality"]``): the timeline in one-second steps - which recordings play (a talk's picture or speech;
  not music, sound effects, stock files from the asset library, stills or graphics), where something is added on
  top (captions, titles, lower thirds, graphics, stills, stock B-roll), the cuts, whether a later part of a recording
  comes before an earlier part (a different structure), the look (text styles and graphics) and the music.
- who recorded each source: a per-source field the owner sets (``OwnershipStore``, ``<data_dir>/originality.json``,
  keyed by the file's path so a recording keeps its answer in every project): "my own recording", "another
  scholar's talk - with permission", "another scholar's talk". Not set counts as another scholar's talk: the strict
  default of owner question 97 (QUESTIONS/OPEN.md).
- ``score(...)``: each second of someone else's recording counts as a risk - fully when nothing of the owner's is
  added, 60 % when only captions / titles / graphics are on it (YouTube and Meta: captions alone are not a
  meaningful change), 15 % when the owner's own recording plays with it (his voice-over or introduction); a
  recording with permission weighs 60 %. Chapters, a translated caption track and a different structure add a few
  points; each similar upload of the last seven days takes 8 points.
- the lighter rule (owner question R15 / 97, 14 Nov: his Bayans are mostly his own recordings): when in 80 % or more
  of the time a talk plays only his own recordings play, the warnings never block (not even with strict on), similar
  uploads warn from 5 a week instead of 3 and take 4 points each instead of 8. Someone else's clips in that video are
  scored exactly as before, the same-talk limits stay, and the content policy is not part of this guard at all.
- ``signature`` / ``history_of`` / ``repetition``: the uploads of the last seven days on the same platform (approved
  or sent packages) compared with this one: the same look, the same nasheed, the same talk, the same length, the same
  title pattern, nearly the same words.

The numbers are Cutroom's own cautious choice: YouTube does not publish how it measures similarity or how many
uploads are too many (report 06: "medium confidence on how YouTube measures similarity"). They live in ``RULES``,
dated, with the sources.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import threading
import uuid

# The rules and Cutroom's numbers, in one place (read 13 Nov 2026; report 06 section 2.2).
RULES = {
    "read": "2026-11-13",
    "sources": ("https://support.google.com/youtube/answer/1311392",           # YPP policies: reused, inauthentic
                "https://www.tubefilter.com/2026/07/13/youtube-inauthentic-content-monetization-policy-update/",
                "https://creators.facebook.com/blog/combating-unoriginal-content"),   # Meta, 14 Jul 2025
    "note": "YouTube publishes no thresholds; these numbers are Cutroom's own cautious choice.",
    "warn_below": 70,               # reused_content warns below this score.
    "similar_at": 0.6,              # Two uploads are similar from this similarity (0-1) on.
    "similar_per_week": 3,          # repetitive: this many similar uploads in the last 7 days.
    "same_source_per_day": 1,       # repetitive: more than this many from one talk on one day (question 12: one a day).
    "same_source_per_week": 7,      # ... or more than this many in 7 days.
    "week_days": 7,
    # The lighter rule for a video made mostly from the owner's own recordings (owner question R15 / 97, 14 Nov:
    # "lighter for his own recordings; it still warns, never blocks"). Mostly = in this share (0-1) or more of the
    # time a talk plays, only his own recordings play. Then: never blocking (not even with strict on), similar uploads
    # warn from own_similar_per_week, and each similar upload takes own_repeat_penalty points. Someone else's clips
    # in the same video are scored as before; the same-talk limits stay (one a day: decision 52).
    "own_mostly": 0.8,
    "own_similar_per_week": 5,
    "own_repeat_penalty": 4,
}
TICK_MS = 1000
MAX_TICKS = 6 * 3600                # A longer timeline is measured in longer steps.
OWNERSHIP = {"own": "my own recording", "permission": "another scholar's talk - with permission",
             "other": "another scholar's talk", "": "not set"}
OWNERSHIP_CHOICES = (("Not set (counted as another scholar's talk)", ""), ("My own recording", "own"),
                     ("Another scholar's talk - with permission", "permission"), ("Another scholar's talk", "other"))
WEIGHT = {"own": 0.0, "permission": 0.6, "other": 1.0, "": 1.0}     # "" = not set: strict (question 97).
COVER = {"untouched": 1.0, "light": 0.6, "own": 0.15}
BONUS = {"chapters": 3, "translation": 5, "reordered": 5, "cuts": 2}
REPEAT_PENALTY, REPEAT_MAX = 8, 40
LEVELS = ((RULES["warn_below"], "good"), (40, "low"), (0, "at risk"))
QUIET_SOUNDS = ("music", "effects", "ambience")    # Not the talk: the music checks judge these.
LIBRARY_FILE = re.compile(r"[\\/]library[\\/](images|videos|audios)[\\/]([0-9a-f]{32})\.[A-Za-z0-9]+$")
DONE_STATES = ("uploaded", "written", "uploading")
FORMAT = "cutroom-publish-originality"
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def clock(ms) -> str:
    seconds = max(0, int(ms or 0)) // 1000
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def path_key(path) -> str:
    """The key of a file in the ownership store: its full path, case-folded as Windows compares paths."""
    text = str(path or "").strip()
    return os.path.normcase(os.path.abspath(text)) if text else ""


def _pct(part: float, whole: float) -> int:
    return int(round(100 * part / whole)) if whole > 0 else 0


# ----------------------------------------------------------------------------- what the timeline holds
def _role(source, track) -> str:
    """"content" (a recording's picture or speech), "light" (something added on top) or "" (not counted)."""
    if source is None or track is None:
        return ""
    if track.kind == "Video" and getattr(track, "hidden", False):
        return ""
    if track.kind == "Audio" and getattr(track, "muted", False):
        return ""
    if getattr(source, "graphic", None) is not None or source.media_type == "Graphic":
        return "light"
    path = os.path.normpath(str(getattr(source, "path", "") or ""))
    if LIBRARY_FILE.search(path) or source.media_type == "Image":
        return "light"       # Stock from the asset library, stills: added pictures, not someone's talk.
    if source.media_type == "Audio" and str(getattr(source, "sound_type", "") or "") in QUIET_SOUNDS:
        return ""
    if source.media_type in ("Video", "Audio") and path:
        return "content"
    return ""


def _look(project, sources: dict) -> str:
    """A short fingerprint of the look: the text styles (font, colour, size, highlight, height band), the
    graphics' kinds and names and the still pictures' files. Two Shorts made with one template have the same look."""
    parts = set()
    height = float(getattr(project, "height", 0) or 1)
    for clip in project.clips:
        source = sources.get(clip.source_id)
        graphic = getattr(source, "graphic", None)
        if clip.is_group or not clip.enabled or source is None:
            continue
        if graphic is None:
            if source.media_type == "Image":     # The same still background: the one-still series of report 06.
                parts.add(("still", path_key(source.path)))
            continue
        if graphic.kind == "text":
            parts.add(("text", str(graphic.font_family), str(graphic.color).lower(), int(graphic.font_size // 8),
                       str(getattr(graphic, "highlight_color", "") or "").lower(),
                       int(4 * float(graphic.y) / height)))
        else:
            parts.add(("graphic", str(graphic.kind), str(source.name)))
    if not parts:
        return ""
    return hashlib.sha1(json.dumps(sorted(parts)).encode("utf-8")).hexdigest()[:12]


def project_facts(project) -> dict:
    """What the guard needs from a Project snapshot (plain data): the timeline's segments [start_ms, end_ms,
    [source ids of the recordings playing], 1 when something is added on top], the recordings (name, path, kind),
    the cut times, whether the order of a recording was changed, the look and the music files."""
    tracks = {track.id: track for track in project.tracks}
    sources = {source.id: source for source in project.sources}
    duration = int(project.duration_ms or 0)
    tick = max(TICK_MS, math.ceil(duration / MAX_TICKS)) if duration else TICK_MS
    count = math.ceil(duration / tick) if duration else 0
    content: list[set] = [set() for _ in range(count)]
    light = bytearray(count)
    used: dict[str, dict] = {}
    by_track: dict[str, list] = {}
    music = set()
    for clip in project.clips:
        if clip.is_group or not clip.enabled or clip.duration_ms <= 0:
            continue
        source, track = sources.get(clip.source_id), tracks.get(clip.track_id)
        role = _role(source, track)
        if source is not None and source.media_type == "Audio" and (
                str(getattr(source, "sound_type", "") or "") == "music"
                or LIBRARY_FILE.search(os.path.normpath(str(source.path or "")))):
            music.add(path_key(source.path))
        if not role:
            continue
        start, end = int(clip.start_ms), int(clip.start_ms + clip.duration_ms)
        first = max(0, math.ceil((start - tick / 2) / tick))
        last = min(count, math.ceil((end - tick / 2) / tick))
        for index in range(first, last):
            if role == "content":
                content[index].add(source.id)
            else:
                light[index] = 1
        if role == "content":
            used.setdefault(source.id, {"name": str(source.name), "path": str(source.path or ""),
                                        "media_type": str(source.media_type)})
            by_track.setdefault(clip.track_id, []).append(clip)
    cuts, reordered = set(), False
    by_source: dict[str, list] = {}
    for clips in by_track.values():
        clips.sort(key=lambda item: item.start_ms)
        for before, after in zip(clips, clips[1:]):
            if abs(after.start_ms - (before.start_ms + before.duration_ms)) > 40:
                continue
            end_in = before.in_ms + before.duration_ms * float(before.speed or 1.0)
            if after.source_id != before.source_id or abs(after.in_ms - end_in) > 100:
                cuts.add(int(after.start_ms))
        for clip in clips:
            by_source.setdefault(clip.source_id, []).append(clip)
    for clips in by_source.values():
        clips.sort(key=lambda item: item.start_ms)
        if any(after.in_ms < before.in_ms - 1000 for before, after in zip(clips, clips[1:])):
            reordered = True
    segments = []
    for index in range(count):
        state = (sorted(content[index]), int(light[index]))
        start, end = index * tick, min(duration, (index + 1) * tick)
        if segments and (segments[-1][2], segments[-1][3]) == state:
            segments[-1][1] = end
        else:
            segments.append([start, end, state[0], state[1]])
    return {"tick_ms": tick, "duration_ms": duration, "segments": segments, "sources": used,
            "cuts": sorted(cuts)[:5000], "cut_count": len(cuts), "reordered": reordered,
            "look": _look(project, sources), "music": sorted(item for item in music if item)}


# ----------------------------------------------------------------------------- who recorded it
class OwnershipStore:
    """originality.json in the extension's data folder: who recorded each source file (keyed by its path) and the
    owner's "strict blocking" choice. Written atomically, one lock per file."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "originality.json"
        name = os.path.normcase(str(self.path))
        with _LOCKS_GUARD:
            self.lock = _LOCKS.setdefault(name, threading.RLock())

    def read(self) -> dict:
        with self.lock:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            data = {}
        sources = data.get("sources") if isinstance(data.get("sources"), dict) else {}
        return {"sources": {key: value for key, value in sources.items() if isinstance(value, dict)
                            and value.get("ownership") in OWNERSHIP},
                "strict_blocking": bool(data.get("strict_blocking", False))}

    def _write(self, data: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".originality.{uuid.uuid4().hex[:8]}.tmp")
        try:
            temporary.write_text(json.dumps({"format": FORMAT, "version": 1, **data}, indent=1, ensure_ascii=False),
                                 encoding="utf-8")
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def ownership(self) -> dict:
        """{path key: "own" / "permission" / "other"}."""
        return {key: value["ownership"] for key, value in self.read()["sources"].items() if value["ownership"]}

    def set(self, path, ownership: str, name: str = "") -> dict:
        """Who recorded the file at ``path``; "" forgets the answer (the strict default again)."""
        ownership = str(ownership or "")
        if ownership not in OWNERSHIP:
            raise ValueError(f"Who recorded it is own, permission, other or empty, not '{ownership}'.")
        key = path_key(path)
        if not key:
            raise ValueError("This source has no file, so there is nothing to mark.")
        with self.lock:
            data = self.read()
            if ownership:
                data["sources"][key] = {"ownership": ownership, "name": str(name or Path(str(path)).name),
                                        "updated": datetime.now().isoformat(timespec="seconds")}
            else:
                data["sources"].pop(key, None)
            self._write(data)
        return data

    def set_strict(self, on: bool) -> dict:
        with self.lock:
            data = self.read()
            data["strict_blocking"] = bool(on)
            self._write(data)
        return data

    def inputs(self) -> dict:
        """What the checks take (checks.Context.originality), without the history."""
        data = self.read()
        return {"ownership": {key: value["ownership"] for key, value in data["sources"].items()},
                "strict_blocking": data["strict_blocking"]}


# ----------------------------------------------------------------------------- the score
def ownership_of(facts: dict, ownership: dict | None) -> dict:
    """{source id: "own" / "permission" / "other" / ""} for the recordings in ``facts`` (project_facts)."""
    known = {path_key(key) if key else key: value for key, value in (ownership or {}).items()}
    return {ident: known.get(path_key(item.get("path")), "") for ident, item in (facts.get("sources") or {}).items()}


def _untouched_runs(segments, owners: dict, cuts) -> list[tuple[int, int]]:
    """The stretches of someone else's recording with nothing added and no cut."""
    runs: list[list[int]] = []
    for start, end, ids, light in segments:
        others = [ident for ident in ids if WEIGHT.get(owners.get(ident, ""), 1.0) > 0]
        mine = [ident for ident in ids if owners.get(ident) == "own"]
        if not others or mine or light:
            continue
        if runs and runs[-1][1] == start:
            runs[-1][1] = end
        else:
            runs.append([start, end])
    pieces = []
    cuts = sorted(cuts or [])
    for start, end in runs:
        edges = [start] + [cut for cut in cuts if start < cut < end] + [end]
        pieces += [(low, high) for low, high in zip(edges, edges[1:])]
    return pieces


def score(facts: dict, ownership: dict | None = None, *, chapters: int = 0, translation: bool = False,
          similar: int = 0, similar_words: str = "") -> dict:
    """The originality score 0-100 with its reasons and what to add. ``facts``: project_facts; ``ownership``
    {path: own / permission / other} (a source not in it is not set: strict); ``chapters``: how many chapters the
    package has; ``translation``: a translated caption track goes with it; ``similar``: similar uploads of the last
    seven days (repetition)."""
    duration = int(facts.get("duration_ms") or 0)
    sources = facts.get("sources") or {}
    owners = ownership_of(facts, ownership)
    risk = third = untouched = lightly = covered = talk = mine = 0.0
    played: dict[str, float] = {}
    for start, end, ids, light in facts.get("segments") or []:
        length = max(0, int(end) - int(start))
        for ident in ids:
            played[ident] = played.get(ident, 0) + length
        others = [ident for ident in ids if WEIGHT.get(owners.get(ident, ""), 1.0) > 0]
        if ids:
            talk += length
            if not others:
                mine += length      # Only his own recordings play here.
        if not others:
            continue
        third += length
        weight = max(WEIGHT.get(owners.get(ident, ""), 1.0) for ident in others)
        if any(owners.get(ident) == "own" for ident in ids):
            cover, covered = "own", covered + length
        elif light:
            cover, lightly = "light", lightly + length
        else:
            cover, untouched = "untouched", untouched + length
        risk += weight * COVER[cover] * length
    content = 100.0 * (1 - risk / duration) if duration else 100.0
    added, bonus = [], 0
    if third:
        if chapters >= 3:
            bonus += BONUS["chapters"]
            added.append(f"{chapters} chapters")
        if translation:
            bonus += BONUS["translation"]
            added.append("a translated caption track")
        if facts.get("reordered"):
            bonus += BONUS["reordered"]
            added.append("a new order of the talk's parts")
        cut_count = int(facts.get("cut_count", len(facts.get("cuts") or [])) or 0)
        if duration and cut_count * 60_000 / duration >= 1:
            bonus += BONUS["cuts"]
            added.append(f"{cut_count} cuts")
    lighter = lighter_rule(mine, talk)
    each = RULES["own_repeat_penalty"] if lighter["used"] else REPEAT_PENALTY
    penalty = min(REPEAT_MAX, each * max(0, int(similar or 0)))
    value = int(round(max(0.0, min(100.0, content + bonus - penalty))))
    level = next(name for floor, name in LEVELS if value >= floor)
    runs = _untouched_runs(facts.get("segments") or [], owners, facts.get("cuts"))
    longest = max(runs, key=lambda run: run[1] - run[0], default=(0, 0))
    reasons, add = [], []
    listed = []
    for ident, ms in sorted(played.items(), key=lambda item: -item[1]):
        item = sources.get(ident) or {}
        owner = owners.get(ident, "")
        listed.append({"id": ident, "name": str(item.get("name", "")), "path": str(item.get("path", "")),
                       "ownership": owner, "words": OWNERSHIP[owner], "share": _pct(ms, duration)})
        name = str(item.get("name", "") or ident)
        if owner == "own":
            reasons.append(f"'{name}' is your own recording ({_pct(ms, duration)} % of the video).")
        elif owner == "permission":
            reasons.append(f"'{name}' is another scholar's talk, used with permission ({_pct(ms, duration)} % of "
                           "the video).")
        elif owner == "other":
            reasons.append(f"'{name}' is another scholar's talk ({_pct(ms, duration)} % of the video).")
        else:
            reasons.append(f"'{name}' ({_pct(ms, duration)} % of the video) is not marked, so Cutroom counts it as "
                           "another scholar's talk (the strict default). Mark it if it is your own recording.")
    if not played:
        reasons.append("No recording of a talk is on the timeline (only pictures, graphics or music).")
    elif not third:
        reasons.append("Everything that plays is your own recording.")
    if untouched:
        reasons.append(f"{_pct(untouched, duration)} % of the video is someone else's recording with nothing of "
                       "yours added (no voice-over, no captions, titles or graphics); the longest piece without a "
                       f"cut is {clock(longest[1] - longest[0])} long, from {clock(longest[0])}.")
    if lightly:
        reasons.append(f"{_pct(lightly, duration)} % has only captions, titles or graphics over someone else's "
                       "recording: YouTube and Meta want more than captions (your explanation, translation, context).")
    if covered:
        reasons.append(f"Your own recording (a voice-over or an introduction) plays over {_pct(covered, duration)} % "
                       "of the video.")
    if added:
        reasons.append("Added value: " + ", ".join(added) + ".")
    if similar:
        reasons.append(f"It looks like {similar} of your uploads of the last {RULES['week_days']} days"
                       f"{f' ({similar_words})' if similar_words else ''}.")
    if value < RULES["warn_below"]:
        if untouched or lightly:
            add.append("add your own introduction or commentary (record your voice over the talk, or put your own "
                       "explanation before it)")
        if third and not translation:
            add.append("add a translated caption track (for example English)")
        if third and chapters < 3 and duration >= 180_000:
            add.append("add chapters")
        if any(owners.get(item["id"], "") == "" for item in listed):
            add.append("mark who recorded each source (My own recording / With permission)")
        if any(owners.get(item["id"]) == "other" for item in listed):
            add.append("keep the scholar's permission, or use your own recording")
        if similar:
            add.append("change the opening, the background, the look or the nasheed")
    return {"score": value, "level": level, "reasons": reasons, "add": add, "sources": listed,
            "third_party_share": _pct(third, duration), "untouched_share": _pct(untouched, duration),
            "light_share": _pct(lightly, duration), "own_share": _pct(covered, duration),
            "longest_untouched_ms": int(longest[1] - longest[0]), "longest_at_ms": int(longest[0]),
            "similar": int(similar or 0), "rules_read": RULES["read"], "lighter": lighter}


def lighter_rule(mine_ms: float, talk_ms: float) -> dict:
    """Whether the lighter rule for the owner's own recordings is used (RULES["own_mostly"]), with a plain line
    that says so and why: {"used", "share" (% of the talk time that is only his own recording), "words"}."""
    share = mine_ms / talk_ms if talk_ms > 0 else 0.0
    used = talk_ms > 0 and share >= RULES["own_mostly"]
    percent = int(share * 100)           # Rounded down: 79.6 % is not shown as 80 %.
    words = ""
    if used:
        words = (f"Lighter rule for your own recordings: in {percent} % of the time a talk plays, only your own "
                 f"recording plays ({int(RULES['own_mostly'] * 100)} % or more is needed). So these warnings never "
                 "stop the approval, not even with Strict on, and similar uploads warn from "
                 f"{RULES['own_similar_per_week']} in {RULES['week_days']} days (not {RULES['similar_per_week']}). "
                 "Other people's clips in this video count as before.")
    return {"used": bool(used), "share": percent, "words": words}


# ----------------------------------------------------------------------------- repetition
def _when(package: dict, now: datetime | None = None) -> datetime:
    """When the package goes (or went) out: its schedule, else when it was last changed; this moment otherwise."""
    for key in ("schedule", "post_at", "updated", "created"):
        text = str(package.get(key) or "")
        if not text:
            continue
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            continue
        return moment if moment.tzinfo else moment.astimezone()
    return now or datetime.now(timezone.utc).astimezone()


def _words(text: str) -> list[str]:
    return sorted({word for word in re.findall(r"\w+", str(text or "").casefold()) if len(word) > 2})[:300]


def _pattern(title: str) -> str:
    return " ".join(re.sub(r"\d+", "#", str(title or "").casefold()).split()[:4])


def signature(package: dict, now: datetime | None = None) -> dict:
    """What is compared between uploads: the platform, when it goes out, the talk it came from, its main
    recording, the look, the music, the length and shape, the title pattern and its words."""
    facts = (package.get("facts") or {}).get("originality") or {}
    played: dict[str, int] = {}
    for start, end, ids, _light in facts.get("segments") or []:
        for ident in ids:
            played[ident] = played.get(ident, 0) + int(end) - int(start)
    main = max(played, key=played.get, default="")
    link = package.get("link") or {}
    parent = f"{link.get('project_id', '')}::{link['parent']}" if link.get("parent") else ""
    return {"id": str(package.get("id", "")), "platform": str(package.get("platform", "")),
            "project_id": str(package.get("project_id", "") or link.get("project_id", "")),
            "sequence": str(package.get("sequence", "") or link.get("sequence", "")),
            "when": _when(package, now).isoformat(), "parent": parent,
            "main": path_key(((facts.get("sources") or {}).get(main) or {}).get("path")) if main else "",
            "look": str(facts.get("look", "")), "music": list(facts.get("music") or []),
            "duration_ms": int(package.get("duration_ms", 0) or 0),
            "vertical": int(package.get("height", 0) or 0) >= int(package.get("width", 0) or 1),
            "title": _pattern(package.get("title", "")), "words": _words(package.get("transcript", ""))}


def similarity(one: dict, other: dict) -> tuple[float, list[str]]:
    """How alike two uploads are (0-1) and in what words."""
    value, words = 0.0, []
    if one.get("look") and one["look"] == other.get("look"):
        value, words = value + 0.3, words + ["the same look"]
    if one.get("music") and set(one["music"]) & set(other.get("music") or []):
        value, words = value + 0.15, words + ["the same nasheed"]
    if (one.get("parent") and one["parent"] == other.get("parent")) or (
            one.get("main") and one["main"] == other.get("main")):
        value, words = value + 0.2, words + ["from the same talk"]
    low, high = sorted((int(one.get("duration_ms") or 0), int(other.get("duration_ms") or 0)))
    if high and low >= 0.9 * high:
        value, words = value + 0.1, words + ["the same length"]
    if one.get("title") and one["title"] == other.get("title"):
        value, words = value + 0.15, words + ["the same title pattern"]
    left, right = set(one.get("words") or []), set(other.get("words") or [])
    if left and right and len(left & right) / len(left | right) >= 0.5:
        value, words = value + 0.1, words + ["nearly the same words"]
    return round(value, 2), words


def history_of(packages, package: dict, now: datetime | None = None) -> list[dict]:
    """The signatures of the uploads to compare with ``package``: the same platform, approved or sent, another
    video (not the same sequence again), within RULES["week_days"] of when this one goes out."""
    mine = signature(package, now)
    moment = datetime.fromisoformat(mine["when"])
    days = timedelta(days=RULES["week_days"])
    found = []
    for item in packages or []:
        if not isinstance(item, dict) or item.get("id") == package.get("id"):
            continue
        if str(item.get("platform", "")) != mine["platform"]:
            continue
        if not (item.get("approved") or item.get("state") in DONE_STATES) or item.get("state") == "failed":
            continue
        other = signature(item, now)
        if mine["project_id"] and (other["project_id"], other["sequence"]) == (mine["project_id"], mine["sequence"]):
            continue
        if abs(datetime.fromisoformat(other["when"]) - moment) <= days:
            found.append(other)
    return found


def repetition(package: dict, history, now: datetime | None = None) -> dict:
    """The similar uploads of the last week and the uploads from the same talk on the same day and in the week."""
    mine = signature(package, now)
    moment = datetime.fromisoformat(mine["when"])
    similar, same_day, same_week = [], 0, 0
    for other in history or []:
        value, words = similarity(mine, other)
        if value >= RULES["similar_at"]:
            similar.append({"id": other.get("id", ""), "value": value, "words": words})
        talk = (mine["parent"] and mine["parent"] == other.get("parent")) or (
            mine["main"] and mine["main"] == other.get("main"))
        if talk:
            same_week += 1
            if datetime.fromisoformat(other["when"]).astimezone(moment.tzinfo).date() == moment.date():
                same_day += 1
    common: dict[str, int] = {}
    for item in similar:
        for word in item["words"]:
            common[word] = common.get(word, 0) + 1
    words = ", ".join(word for word, _count in sorted(common.items(), key=lambda pair: -pair[1])[:3])
    return {"similar": similar, "similar_words": words, "same_source_day": same_day, "same_source_week": same_week,
            "vertical": mine["vertical"]}


def assess(package: dict, facts: dict, guard: dict | None = None) -> dict:
    """The score of a package (checks.reused_content and checks.repetitive): its facts, the owner's ownership
    marks and strict choice, and the history of the last week (guard: checks.Context.originality)."""
    guard = guard or {}
    now = guard.get("now")
    now = datetime.fromisoformat(now) if isinstance(now, str) and now else None
    repeated = repetition(package, guard.get("history") or [], now)
    tracks = facts.get("caption_tracks") or []
    translation = any(item.get("translation") and item.get("cues") for item in tracks if isinstance(item, dict))
    report = score(facts.get("originality") or {}, guard.get("ownership") or {},
                   chapters=len(package.get("chapters") or []), translation=translation,
                   similar=len(repeated["similar"]), similar_words=repeated["similar_words"])
    report["repetition"] = repeated
    report["strict_blocking"] = bool(guard.get("strict_blocking", False))     # The owner's choice, as he set it.
    report["blocks"] = report["strict_blocking"] and not report["lighter"]["used"]
    report["similar_per_week"] = RULES["own_similar_per_week" if report["lighter"]["used"] else "similar_per_week"]
    return report


def blocks(report: dict) -> bool:
    """Whether a warning of this report stops the approval: strict blocking is on and the lighter rule for the
    owner's own recordings is not used. A report without "blocks" (made before 14 Nov) follows strict alone."""
    if "blocks" in report:
        return bool(report["blocks"])
    return bool(report.get("strict_blocking")) and not (report.get("lighter") or {}).get("used")


__all__ = ["BONUS", "COVER", "OWNERSHIP", "OWNERSHIP_CHOICES", "OwnershipStore", "RULES", "WEIGHT", "assess",
           "blocks", "history_of", "lighter_rule", "ownership_of", "path_key", "project_facts", "repetition",
           "score", "signature", "similarity"]
