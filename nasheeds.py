"""Islamic audio (decisions R15, Q14, X13 and 27; research: docs/research/NASHEED_SOURCES.md).

Three parts:

1. The nasheed library (NasheedLibrary): the owner chooses folders of his own nasheeds and voice-only Islamic audio,
   and Cutroom indexes the files IN PLACE (nothing is copied, moved or downloaded) in <data>/nasheeds/library.json.
   Each track keeps a licence record in the asset library's provenance shape (asset_library.PROVENANCE_FIELDS:
   source, author, license, url, credit, licence_url, source_id, use), so a track and a library asset describe
   their origin the same way. A file from the owner's folder is "owner's own"; a file from ANY other source
   (add_file; question 46 of 14 November: "from anywhere, plus my folder") keeps its source, licence and credit
   line, and its licence decides (licence_check): CC0, CC BY, the YouTube Audio Library and Pixabay are allowed, a
   required credit is recorded, a non-commercial or no-derivatives licence is refused (the channel is monetised),
   and a track without a known licence is kept with a warning. His own folders come first in the list. The
   research's sources (CANDIDATE_SOURCES) stay listed with their notes; approve_source no longer gates a file. The
   asset library is not used for the files themselves because it COPIES every file into the data folder, and a
   nasheed folder can be large. For each track the owner can also note what he heard: voice only, voice and daff,
   or instruments.

2. The "Islamic video" setting (Project.islamic_video, schema 16): "on", "off" or "" (automatic). Automatic means on
   when the Media Bin holds a protected range (recitation or a quotation), when the Auto Edit goal is a Bayan / Quran
   one, or when a Bayan skill guides the plan. While it is on, ordinary music (a file whose kind of sound is music
   and which is not in the nasheed library) is not offered automatically (ordinary_music lists what to leave out),
   and placing it gives one plain warning (MUSIC_WARNING). The owner's own choice is never blocked.

3. The nasheed's level (nasheed_keys, used by Editor.fit_nasheed / audio.fit_nasheed): under speech a nasheed sits
   about -12 dB (presets -6 / -12 / -18), it is silent under every protected range as it lies on the timeline, and
   it keeps its own level where nobody speaks. It is written as the clip's VOLUME KEYS, not as a mix rule: keys are
   one undo step, the timeline draws them, the mixer already plays them in preview, export, ranges and stems, and
   the owner can change any of them by hand. The track's ducking (a compressor keyed by the dialogue track) knows
   nothing of recitation, so it cannot mute there; the keys can. rules_engine's "No music under recitation" check
   reads the same keys (loudest_db) and passes a nasheed that is silent under the recitation.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from asset_library import KINDS, MAX_BYTES, PROVENANCE_FIELDS, provenance_of

FORMAT = "cutroom-nasheed-library"
VERSION = 1
AUDIO_SUFFIXES = KINDS["audio"]
OWNER_SOURCE = "owner's own"
MAX_TRACKS = 20_000
# What the owner heard (the research's advice: record it by ear, never from the publisher's word alone).
VOICES = ("", "voice only", "voice and daff", "instruments")
# The online sources found by the research, in its order, for the owner to approve once (X13). None is approved
# until he says so; Cutroom never downloads from any of them by itself.
CANDIDATE_SOURCES = (
    ("Aswati", "https://aswati.co/license", "Voice-only tracks made by the publisher; free pack by e-mail."),
    ("YouTube Audio Library", "https://support.google.com/youtube/answer/3376882",
     "Safe on YouTube only; mostly instrumental; Creative Commons tracks need the credit text."),
    ("Pixabay Music", "https://pixabay.com/service/license-summary/",
     "Track by track after listening; avoid tracks with the Content ID shield."),
)

ISLAMIC_MODES = ("", "on", "off")  # "" = automatic.
ISLAMIC_SKILLS = {"bayan-etiquette"}
ISLAMIC_GOAL_WORDS = ("bayan", "quran", "khutbah", "dars", "tafsir", "naat", "islamic")
MUSIC_WARNING = "Ordinary music in an Islamic video - use a nasheed instead?"

UNDER_SPEECH_PRESETS = (-6.0, -12.0, -18.0)
DEFAULT_UNDER_SPEECH_DB = -12.0
UNDER_SPEECH_RANGE = (-40.0, 0.0)
MUTE_DB = -60.0       # The lowest a volume key holds: silent under recitation.
MUTED_DB = -50.0      # At or below this (clip, track and key together) the rules count a clip as silent.
SPEECH_GAP_MS = 1500  # Pauses shorter than this stay under the speech level: the nasheed does not pump.
RAMP_DOWN_MS = 300    # The nasheed steps back BEFORE the speech or the recitation starts...
RAMP_UP_MS = 600      # ...and comes back AFTER it ends, so the recitation itself is fully silent.
MAX_KEYS = 500        # project.py's limit per clip.


# ----- the library
class NasheedLibrary:
    """The owner's nasheed folders and their tracks, indexed in place under <data>/nasheeds/library.json."""

    def __init__(self, data_dir):
        self.root = Path(data_dir) / "nasheeds"
        self.index = self.root / "library.json"

    def _read(self) -> dict:
        try:
            data = json.loads(self.index.read_text(encoding="utf-8"))
            if data.get("format") == FORMAT and data.get("version") == VERSION:
                data.setdefault("folders", [])
                data.setdefault("tracks", [])
                data.setdefault("approved_sources", [])
                for track in data["tracks"]:
                    track["provenance"] = provenance_of(track)
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {"format": FORMAT, "version": VERSION, "folders": [], "tracks": [], "approved_sources": []}

    def _write(self, data: dict) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix=".library.", suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2, ensure_ascii=False)
            os.replace(name, self.index)
        finally:
            Path(name).unlink(missing_ok=True)

    # folders
    def folders(self) -> list[str]:
        return list(self._read()["folders"])

    def add_folder(self, path) -> dict:
        """Index a folder of the owner's own nasheeds (and its subfolders). Returns {"added", "updated", "missing"}."""
        folder = Path(path)
        if not folder.is_dir():
            raise ValueError("Choose a folder that exists.")
        data = self._read()
        key = _key(folder)
        if key not in {_key(item) for item in data["folders"]}:
            data["folders"].append(str(folder.resolve()))
        counts = self._scan(data, [folder])
        self._write(data)
        return counts

    def remove_folder(self, path) -> int:
        """Stop indexing a folder. Its owner's-own tracks leave the library (the files stay where they are); tracks
        imported from an approved source keep their record. Returns how many tracks left."""
        data = self._read()
        key = _key(path)
        if key not in {_key(item) for item in data["folders"]}:
            raise ValueError("That folder is not in the nasheed library.")
        data["folders"] = [item for item in data["folders"] if _key(item) != key]
        before = len(data["tracks"])
        data["tracks"] = [track for track in data["tracks"]
                          if not (track.get("origin") == "owner" and _key(track.get("folder", "")) == key)]
        self._write(data)
        return before - len(data["tracks"])

    def refresh(self) -> dict:
        """Look through every folder again: new files are added, changed files get a new checksum, files that are
        gone are marked missing (their record stays, so the owner's notes are not lost)."""
        data = self._read()
        counts = self._scan(data, [Path(item) for item in data["folders"]])
        self._write(data)
        return counts

    def _scan(self, data: dict, folders) -> dict:
        from checksums import file_sha256
        by_path = {_key(track["path"]): track for track in data["tracks"]}
        counts = {"added": 0, "updated": 0, "missing": 0}
        for folder in folders:
            folder_key = _key(folder)
            seen = set()
            if folder.is_dir():
                for file in sorted(folder.rglob("*")):
                    if not file.is_file() or file.suffix.lower() not in AUDIO_SUFFIXES:
                        continue
                    stat = file.stat()
                    if stat.st_size > MAX_BYTES:
                        continue
                    key = _key(file)
                    seen.add(key)
                    track = by_path.get(key)
                    if track is None:
                        if len(data["tracks"]) >= MAX_TRACKS:
                            raise ValueError(f"The nasheed library holds at most {MAX_TRACKS} files.")
                        track = {"id": uuid4().hex, "path": str(file.resolve()), "name": file.stem[:120],
                                 "folder": str(folder.resolve()), "origin": "owner", "voice": "",
                                 "provenance": owner_provenance(), "added": _now()}
                        data["tracks"].append(track)
                        by_path[key] = track
                        counts["added"] += 1
                    elif (track.get("size") == stat.st_size and track.get("mtime") == int(stat.st_mtime)
                          and not track.get("missing")):
                        continue
                    else:
                        counts["updated"] += 1
                    track.update(size=stat.st_size, mtime=int(stat.st_mtime), sha256=file_sha256(file),
                                 missing=False)
            for track in data["tracks"]:
                if not track.get("folder"):
                    continue  # A file from a source (add_file) belongs to no folder.
                if (_key(track.get("folder", "")) == folder_key and _key(track["path"]) not in seen
                        and not track.get("missing")):
                    track["missing"] = True
                    counts["missing"] += 1
        return counts

    # approved sources (X13: the owner approves the list once; a new source asks again)
    def approved_sources(self) -> list[str]:
        return list(self._read()["approved_sources"])

    def approve_source(self, name: str) -> None:
        name = str(name or "").strip()[:120]
        if not name:
            raise ValueError("Name the source to approve.")
        data = self._read()
        if name.casefold() not in {item.casefold() for item in data["approved_sources"]}:
            data["approved_sources"].append(name)
            self._write(data)

    def withdraw_source(self, name: str) -> None:
        data = self._read()
        data["approved_sources"] = [item for item in data["approved_sources"]
                                    if item.casefold() != str(name).strip().casefold()]
        self._write(data)

    def add_file(self, path, provenance: dict, *, voice: str = "", name: str = "") -> dict:
        """Index one file the owner took from any source (question 46: "from anywhere, plus my folder"), with its
        source, licence and credit line (the file stays where it is). The licence decides (licence_check): one that
        forbids a monetised video (non-commercial) or changes (no derivatives) is refused; one that needs a credit
        gets its credit line recorded (written from the author and the licence when none is given); an unknown
        licence is kept with a warning. A file already in the library gets the new record."""
        from checksums import file_sha256
        file = Path(path)
        if not file.is_file() or file.suffix.lower() not in AUDIO_SUFFIXES:
            raise ValueError(f"Choose a sound file ({' / '.join(AUDIO_SUFFIXES)}).")
        if file.stat().st_size > MAX_BYTES:
            raise ValueError("The file is larger than 200 MB.")
        record = {key: str((provenance or {}).get(key, "") or "")[:500] for key in PROVENANCE_FIELDS}
        if not record["source"].strip():
            raise ValueError("Write where the file comes from, so the record can prove it later.")
        if voice not in VOICES:
            raise ValueError("What was heard is voice only, voice and daff, or instruments.")
        record, check = checked_provenance(record, name or file.stem)
        data = self._read()
        key = _key(file)
        track = next((item for item in data["tracks"] if _key(item["path"]) == key), None)
        if track is None:
            if len(data["tracks"]) >= MAX_TRACKS:
                raise ValueError(f"The nasheed library holds at most {MAX_TRACKS} files.")
            track = {"id": uuid4().hex, "path": str(file.resolve()), "folder": "", "added": _now()}
            data["tracks"].append(track)
        stat = file.stat()
        track.update(name=(name or file.stem)[:120], origin="source", voice=voice, provenance=record,
                     licence_check=check, size=stat.st_size, mtime=int(stat.st_mtime), sha256=file_sha256(file),
                     missing=False)
        self._write(data)
        return dict(track)

    # tracks
    def tracks(self, query: str = "", *, include_missing: bool = False) -> list[dict]:
        """The tracks whose name, path, what was heard or licence record hold every word of ``query``."""
        words = [word for word in str(query).casefold().split() if word]
        result = []
        for track in self._read()["tracks"]:
            if track.get("missing") and not include_missing:
                continue
            text = " ".join([track.get("name", ""), track["path"], track.get("voice", ""),
                             *track["provenance"].values()]).casefold()
            if all(word in text for word in words):
                track["licence_check"] = track.get("licence_check") or licence_check(
                    track["provenance"].get("license", ""), track["provenance"].get("source", ""))
                result.append(track)
        # His own folders first (question 46), then the tracks from other sources; by name within each.
        return sorted(result, key=lambda track: (track.get("origin") != "owner", track.get("name", "").casefold()))

    def find(self, path) -> dict | None:
        try:
            key = _key(path)
        except ValueError:
            return None
        return next((track for track in self._read()["tracks"] if _key(track["path"]) == key), None)

    def is_nasheed(self, path) -> bool:
        track = self.find(path) if path else None
        return track is not None and not track.get("missing")

    def update(self, track_id: str, *, name=None, voice=None, provenance=None) -> dict:
        data = self._read()
        track = next((item for item in data["tracks"] if item["id"] == track_id), None)
        if track is None:
            raise ValueError("That nasheed is no longer in the library.")
        if voice is not None:
            if voice not in VOICES:
                raise ValueError("What was heard is voice only, voice and daff, or instruments.")
            track["voice"] = voice
        if name is not None:
            track["name"] = str(name)[:120] or track["name"]
        if provenance is not None:
            record = {key: str(provenance.get(key, "") or "")[:500] for key in PROVENANCE_FIELDS}
            track["provenance"], track["licence_check"] = checked_provenance(record, track.get("name", ""))
        self._write(data)
        return dict(track)


def owner_provenance() -> dict:
    record = dict.fromkeys(PROVENANCE_FIELDS, "")
    record.update(source=OWNER_SOURCE, license=OWNER_SOURCE)
    return record


# ----- licences (question 46: any source whose licence allows a monetised video)
LICENCE_OK, LICENCE_CREDIT, LICENCE_WARNING, LICENCE_REFUSED = "ok", "credit", "warning", "refused"
_NON_COMMERCIAL = re.compile(r"\bnc\b|non ?commercial|not for commercial|personal use only|no commercial")
_NO_DERIVATIVES = re.compile(r"\bnd\b|no ?deriv|noderiv|no changes|no modification")
_CC_BY = re.compile(r"\bcc ?by\b|\bcreative commons (?:attribution|by)\b|\battribution\b")
_FREE = re.compile(r"\bcc ?0\b|\bcc ?zero\b|public domain|\bpd\b|no rights reserved")
# Licences of the sources the research found (docs/research/NASHEED_SOURCES.md) that allow a monetised video.
KNOWN_LICENCES = (
    (re.compile(r"youtube audio library"), "the YouTube Audio Library's licence (safe on YouTube)"),
    (re.compile(r"pixabay"), "the Pixabay Content License"),
    (re.compile(r"aswati"), "the Aswati Content License"),
)
REFUSED_NC = ("Its licence does not allow commercial use (non-commercial), and the channel is monetised, so this "
              "track is not added.")
REFUSED_ND = ("Its licence does not allow changes (no derivatives); a nasheed under a talk is always changed (cut, "
              "looped, made quieter), so this track is not added.")
UNKNOWN_WARNING = ("The licence of this track is not known. Check it before a monetised video uses it; until then it "
                   "is marked with this warning.")
NEEDS_AUTHOR = ("This licence needs a credit line with the author's name. Write the author, or the credit line "
                "itself, then add the track again.")


def _plain(text: str) -> str:
    return re.sub(r"[\s\-_/.,;:()]+", " ", str(text or "").casefold()).strip()


def licence_check(licence: str, source: str = "") -> dict:
    """What a licence allows for a monetised Islamic video: {"verdict": ok / credit / warning / refused, "note"}.
    CC0, public domain, the owner's own and the licences of the YouTube Audio Library, Pixabay and Aswati are ok;
    CC BY (and BY-SA) need a credit (as does a YouTube Audio Library track marked "attribution required"); a
    non-commercial (NC) or no-derivatives (ND) licence is refused; anything else is a warning."""
    text, where = _plain(licence), _plain(source)
    if text == _plain(OWNER_SOURCE) or (not text and where == _plain(OWNER_SOURCE)):
        return {"verdict": LICENCE_OK, "note": "Your own file."}
    if _NON_COMMERCIAL.search(text):
        return {"verdict": LICENCE_REFUSED, "note": REFUSED_NC}
    if _NO_DERIVATIVES.search(text):
        return {"verdict": LICENCE_REFUSED, "note": REFUSED_ND}
    if _FREE.search(text):
        return {"verdict": LICENCE_OK, "note": "Free to use (CC0 / public domain); a credit is kind but not needed."}
    for pattern, name in KNOWN_LICENCES:
        if pattern.search(text) or (not text and pattern.search(where)):
            if "attribution" in text or "credit" in text:
                return {"verdict": LICENCE_CREDIT, "note": f"Allowed under {name}; the author must be credited in "
                                                           "the video's description."}
            return {"verdict": LICENCE_OK, "note": f"Allowed under {name}."}
    if _CC_BY.search(text):
        share = " Share-alike: changes of the track itself stay under the same licence." if "sa" in text.split() \
            else ""
        return {"verdict": LICENCE_CREDIT, "note": "Allowed with a credit line in the video's description (Creative "
                                                   f"Commons Attribution).{share}"}
    return {"verdict": LICENCE_WARNING, "note": UNKNOWN_WARNING}


def checked_provenance(record: dict, name: str = "") -> tuple[dict, dict]:
    """(the record, its licence_check) for a track from a source: refused licences raise a ValueError with the
    reason; a licence that needs a credit gets one written when none is given ('"Name" by Author, licence, url')."""
    record = dict(record)
    check = licence_check(record.get("license", ""), record.get("source", ""))
    if check["verdict"] == LICENCE_REFUSED:
        raise ValueError(check["note"])
    if check["verdict"] == LICENCE_CREDIT and not record.get("credit", "").strip():
        author = record.get("author", "").strip()
        if not author:
            raise ValueError(NEEDS_AUTHOR)
        parts = [f"\"{name}\" by {author}" if name else f"By {author}", record.get("license", "").strip(),
                 record.get("url", "").strip()]
        record["credit"] = ", ".join(part for part in parts if part)[:500]
    return record, check


def _key(path) -> str:
    from project import normalized_path
    return normalized_path(str(path))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ----- the "Islamic video" setting
def islamic_goal(goal: str) -> bool:
    """Whether an Auto Edit goal (its key or title) is a Bayan / Quran one."""
    text = str(goal or "").casefold()
    return any(word in text for word in ISLAMIC_GOAL_WORDS)


def is_islamic(project, goal: str = "", skills=()) -> bool:
    """The project's "Islamic video" setting: the owner's "on" / "off", or automatically on when the Media Bin holds a
    protected range (recitation or a quotation), for a Bayan / Quran goal, or with a Bayan skill (skill ids)."""
    mode = getattr(project, "islamic_video", "") if project is not None else ""
    if mode in ("on", "off"):
        return mode == "on"
    if project is not None and any(getattr(source, "protected_ranges", None) for source in project.sources):
        return True
    return islamic_goal(goal) or bool(set(skills or ()) & ISLAMIC_SKILLS)


def ordinary_music(project, library=None) -> list[str]:
    """Media Bin ids of ordinary music: media whose kind of sound is music and that is not in the nasheed library.
    In an Islamic video these are not offered automatically (Auto Edit's plans, picks of music). Cutroom's own
    voice-only beds (bed_library, resources/music) are nasheeds, never ordinary music."""
    import bed_library
    result = []
    for source in getattr(project, "sources", ()):
        if getattr(source, "sound_type", "") != "music":
            continue
        if library is not None and library.is_nasheed(source.path):
            continue
        if bed_library.is_shipped_nasheed(getattr(source, "path", "")):
            continue
        result.append(source.id)
    return result


def music_warning(project, source_ids=None, library=None) -> str:
    """MUSIC_WARNING when the project is an Islamic video and one of these media (all music when None) is ordinary
    music; "" otherwise. A warning only: the owner's choice is never blocked."""
    if project is None or not is_islamic(project):
        return ""
    ordinary = set(ordinary_music(project, library))
    chosen = ordinary if source_ids is None else ordinary & set(source_ids)
    return MUSIC_WARNING if chosen else ""


# ----- the nasheed's level under speech and recitation
def speech_spans(project, exclude_clip_id: str = "") -> list[list[int]]:
    """Where someone speaks on the timeline, merged across pauses shorter than SPEECH_GAP_MS: the words of media
    with word timings; otherwise the whole clip of dialogue (its kind of sound) or of a camera's own sound."""
    spans = []
    for clip in project.clips:
        if clip.id == exclude_clip_id or clip.is_group or not clip.enabled or not clip.sound:
            continue
        source = project.source(clip.source_id)
        if not source.has_audio or source.sound_type in ("music", "effects", "ambience"):
            continue
        speed = float(clip.speed or 1.0)
        shown_to = clip.in_ms + clip.duration_ms * speed
        if source.transcript_words:
            for word in source.transcript_words:
                start, end = max(float(word[0]), clip.in_ms), min(float(word[1]), shown_to)
                if end > start:
                    spans.append([clip.start_ms + round((start - clip.in_ms) / speed),
                                  clip.start_ms + round((end - clip.in_ms) / speed)])
        elif source.sound_type == "dialogue" or (source.sound_type == "" and source.has_video):
            spans.append([clip.start_ms, clip.end_ms])
    return _merge(spans, SPEECH_GAP_MS)


def recitation_spans(project, exclude_clip_id: str = "") -> list[list[int]]:
    """The protected ranges (recitation, quotations) as they lie on the timeline (rules_engine's own mapping)."""
    from rules_engine import _protected_spans
    return _merge([[start, end] for start, end, clip in _protected_spans(project) if clip.id != exclude_clip_id], 0)


def _merge(spans, gap: int) -> list[list[int]]:
    merged: list[list[int]] = []
    for start, end in sorted(spans):
        if merged and start - merged[-1][1] <= gap:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return merged


def _inside(spans, time: float) -> bool:
    return any(start <= time < end for start, end in spans)


def level_plan(project, clip, under_speech_db: float = DEFAULT_UNDER_SPEECH_DB) -> list[tuple[int, int, float]]:
    """(timeline start, end, dB) pieces covering the clip: MUTE_DB under protected ranges, ``under_speech_db`` under
    speech, 0 dB (the clip's own level) elsewhere. A short loud piece between two quieter ones takes the quieter
    level, so the nasheed never jumps up for a moment between two sentences or before a verse."""
    low, high = clip.start_ms, clip.end_ms
    speech = speech_spans(project, clip.id)
    muted = recitation_spans(project, clip.id)
    points = {low, high}
    for start, end in speech + muted:
        points.update(point for point in (start, end) if low < point < high)
    pieces: list[list] = []
    times = sorted(points)
    for start, end in zip(times, times[1:]):
        middle = (start + end) / 2
        level = MUTE_DB if _inside(muted, middle) else float(under_speech_db) if _inside(speech, middle) else 0.0
        if pieces and pieces[-1][2] == level:
            pieces[-1][1] = end
        else:
            pieces.append([start, end, level])
    changed = True
    while changed:
        changed = False
        for index in range(1, len(pieces) - 1):
            piece = pieces[index]
            left, right = pieces[index - 1][2], pieces[index + 1][2]
            if piece[1] - piece[0] < SPEECH_GAP_MS and piece[2] > max(left, right) and piece[2] != MUTE_DB:
                piece[2] = min(left, right) if MUTE_DB in (left, right) else max(left, right)
                changed = True
        joined: list[list] = []
        for piece in pieces:
            if joined and joined[-1][2] == piece[2]:
                joined[-1][1] = piece[1]
            else:
                joined.append(piece)
        pieces = joined
    return [(start, end, level) for start, end, level in pieces]


def nasheed_keys(project, clip, under_speech_db: float = DEFAULT_UNDER_SPEECH_DB) -> list[list]:
    """The clip's volume keys [[clock ms, dB], ...] for level_plan: each step down ends where the speech or the
    recitation starts, each step up starts where it ends. [] when the nasheed keeps its own level throughout."""
    pieces = level_plan(project, clip, under_speech_db)
    if len(pieces) == 1 and pieces[0][2] == 0.0:
        return []
    offset, low, high = clip.effect_offset_ms, clip.start_ms, clip.end_ms
    keys: list[list] = []

    def add(time: float, gain: float) -> None:
        clock = int(round(min(max(time, low), high))) - low + offset
        if keys and clock <= keys[-1][0]:
            if gain == keys[-1][1]:
                return
            clock = keys[-1][0] + 1
            if clock > high - low + offset:
                keys[-1][1] = gain
                return
        keys.append([clock, round(float(gain), 2)])

    add(low, pieces[0][2])
    for before, after in zip(pieces, pieces[1:]):
        boundary = after[0]
        if after[2] < before[2]:
            ramp = min(RAMP_DOWN_MS, (before[1] - before[0]) / 3)
            add(boundary - ramp, before[2])
            add(boundary, after[2])
        else:
            ramp = min(RAMP_UP_MS, (after[1] - after[0]) / 3)
            add(boundary, before[2])
            add(boundary + ramp, after[2])
    add(high, pieces[-1][2])
    # Keys in the middle of three equal ones say nothing.
    keys = [key for index, key in enumerate(keys)
            if not (0 < index < len(keys) - 1 and keys[index - 1][1] == key[1] == keys[index + 1][1])]
    if len(keys) > MAX_KEYS:
        raise ValueError("The speech under this nasheed changes too often for its volume keys. Shorten the clip "
                         "or split it, then fit each part.")
    return keys


def key_db(keys, clock_ms: float) -> float:
    """A clip's volume-key gain at a clock time (linear between keys, held before the first and after the last)."""
    if not keys:
        return 0.0
    if clock_ms <= keys[0][0]:
        return float(keys[0][1])
    for (t0, g0), (t1, g1) in zip(keys, keys[1:]):
        if t0 <= clock_ms <= t1:
            return float(g0) + (float(g1) - float(g0)) * (clock_ms - t0) / max(1, t1 - t0)
    return float(keys[-1][1])


def loudest_db(project, clip, start_ms: int, end_ms: int) -> float:
    """The clip's loudest gain (clip gain + track gain + volume keys) over a timeline range it covers."""
    base = float(clip.audio_gain_db) + float(project.track(clip.track_id).gain_db or 0.0)
    keys = clip.volume_keys
    if not keys:
        return base
    low, high = max(start_ms, clip.start_ms), min(end_ms, clip.end_ms)
    offset = clip.effect_offset_ms - clip.start_ms
    clocks = [low + offset, high + offset] + [key[0] for key in keys if low + offset <= key[0] <= high + offset]
    return base + max(key_db(keys, clock) for clock in clocks)


# ----- the long talk's background nasheed (decision 51; question 58; R39)
BACKGROUND_TRACK = "Background Nasheed"
BACKGROUND_UNDER_SPEECH_DB = -20.0  # VERY low under speech (Fit Nasheed's default is -12 dB); no research says other.
LONG_TALK_MS = 10 * 60 * 1000       # A long talk: an Islamic video of 10 minutes or more.
MIN_PIECE_MS = 2000                 # No piece of the nasheed shorter than this (except the end of the track).
CUT_FADE_MS = 300                   # A short fade where the nasheed stops or resumes (always at a phrase end).
PHRASE_QUIET_MS = 250               # A phrase end: the voice rests at least this long.
MAX_PIECES = 2000
BACKGROUND_LABEL = "Background nasheed"


def talk_end(project, track_id: str = "") -> int:
    """Where the talk ends on the timeline: the last clip's end, the background nasheed's own track left out."""
    return max((clip.end_ms for clip in project.clips if clip.track_id != track_id and not clip.parent_id),
               default=0)


def is_long_talk(project, track_id: str = "") -> bool:
    """An Islamic video (is_islamic) of LONG_TALK_MS or more: where a background nasheed plays very low."""
    return is_islamic(project) and talk_end(project, track_id) >= LONG_TALK_MS


def phrase_ends(speech_map) -> list[int]:
    """The nasheed's phrase ends in its own time (ms): the middle of each rest of the voice at least PHRASE_QUIET_MS
    long (speech_map.SpeechMap: frames that are not SPEECH). A cut or a loop there falls between two phrases (R39)."""
    from speech_map import SPEECH
    frame = int(speech_map.frame_ms)
    ends, run = [], 0
    classes = list(speech_map.classes)
    for index, value in enumerate(classes + [SPEECH]):
        if value != SPEECH:
            run += 1
            continue
        if run * frame >= PHRASE_QUIET_MS and index - run > 0:
            ends.append(int((index - run / 2) * frame))
        run = 0
    return ends


def measure_phrase_ends(path, cancel_event=None) -> list[int]:
    """phrase_ends of a sound file (speech_map.get_map: slow, on a worker thread); [] when it cannot be measured."""
    import speech_map
    found = speech_map.get_map(str(path), cancel_event)
    return phrase_ends(found) if found is not None else []


def _clean_ends(ends, duration_ms: int) -> list[int]:
    return sorted({int(value) for value in ends or () if isinstance(value, (int, float))
                   and not isinstance(value, bool) and 0 < value < duration_ms})


def background_pieces(project, duration_ms: int, ends, track_id: str = "") -> list[tuple[int, int, int]]:
    """Where the nasheed plays: (timeline start, its own time, length) pieces from 0 to the talk's end. It PAUSES
    during every protected range (recitation): it stops at its last phrase end before the recitation starts and
    resumes after it from that same point (not muted while it plays on). It is cut only at a phrase end (``ends``,
    its own time) and loops only at the end of the track (R39); a gap with no phrase end in reach stays silent."""
    end = talk_end(project, track_id)
    paused = [span for span in recitation_spans(project) if span[1] > 0 and span[0] < end]
    gaps, cursor = [], 0
    for low, high in paused:
        if low > cursor:
            gaps.append((cursor, min(low, end)))
        cursor = max(cursor, high)
    if cursor < end:
        gaps.append((cursor, end))
    stops = _clean_ends(ends, duration_ms) + [duration_ms]
    pieces, position = [], 0
    for low, high in gaps:
        at = low
        while high - at >= min(MIN_PIECE_MS, duration_ms - position) > 0:
            reach = position + (high - at)
            stop = duration_ms if duration_ms <= reach else max(
                (value for value in stops if position + MIN_PIECE_MS <= value <= reach), default=None)
            if stop is None:
                break  # No phrase end in reach: silent until the recitation (never a cut inside a phrase).
            pieces.append((at, position, stop - position))
            if len(pieces) > MAX_PIECES:
                raise ValueError("The talk changes too often for one background nasheed. Use a longer nasheed.")
            at += stop - position
            position = 0 if stop >= duration_ms else stop
    return pieces


def _background_clips(project, source, ends, under_speech_db: float, track_id: str) -> list:
    """The background nasheed's clips for background_pieces, each with its volume keys (nasheed_keys: very low
    under speech) and a short fade where it stops or resumes inside the track."""
    from project import Clip, new_id
    clips = []
    duration = int(source.duration_ms)
    for at, own, length in background_pieces(project, duration, ends, track_id):
        fade = int(min(CUT_FADE_MS, length // 3))
        clips.append(Clip(new_id(), source.id, track_id, at, own, length, label=BACKGROUND_LABEL,
                          audio_fade_in_ms=fade if own > 0 else 0,
                          audio_fade_out_ms=fade if own + length < duration else 0))
    project.clips += clips  # For a moment, so each clip's keys are worked out where it lies.
    try:
        for clip in clips:
            clip.volume_keys = nasheed_keys(project, clip, under_speech_db)
    finally:
        made = {clip.id for clip in clips}
        project.clips = [clip for clip in project.clips if clip.id not in made]
    return clips


def lay_background_nasheed(self, source_id: str, phrase_ends_ms: list | None = None,
                           under_speech_db: float = BACKGROUND_UNDER_SPEECH_DB) -> dict:
    """The long talk's background nasheed (decision 51): ``source_id`` (a nasheed in the Media Bin) on the
    "Background Nasheed" track from the start of the talk to its end - BACKGROUND_UNDER_SPEECH_DB (very low) under
    speech, PAUSED during recitation (it stops before it and resumes after it from where it stopped), cut only at
    its phrase ends (``phrase_ends_ms``, its own time, measured by the window: measure_phrase_ends) and looped only
    at its end. Earlier clips on that track are replaced. After every later edit of the talk the layout is kept up
    to date by itself, in the same undo step (keep_background). ONE undo. Returns {"track_id", "clips", "paused",
    "level_db", "notes"}."""
    if phrase_ends_ms is not None and (not isinstance(phrase_ends_ms, (list, tuple)) or any(
            isinstance(value, bool) or not isinstance(value, (int, float)) for value in phrase_ends_ms)):
        raise ValueError("Phrase ends are a list of times in the nasheed (ms).")
    if (isinstance(under_speech_db, bool) or not isinstance(under_speech_db, (int, float))
            or not UNDER_SPEECH_RANGE[0] <= under_speech_db <= UNDER_SPEECH_RANGE[1]):
        raise ValueError("The level under speech must be between -40 and 0 dB (for example -20).")
    source = self.project.source(source_id)
    known = dict(getattr(self, "nasheed_phrase_ends", None) or {})
    ends = list(phrase_ends_ms) if phrase_ends_ms is not None else known.get(source.path, [])
    if phrase_ends_ms is not None:
        known[source.path] = ends
        self.nasheed_phrase_ends = known  # Remembered for keeping it up to date (this editor only).

    def change(project) -> dict:
        from project import Track, new_id
        nasheed = project.source(source_id)
        if not nasheed.has_audio or nasheed.media_type not in ("Audio", "Video"):
            raise ValueError(f"{nasheed.name} has no sound to play under the talk.")
        if nasheed.duration_ms < MIN_PIECE_MS:
            raise ValueError(f"{nasheed.name} is too short for a background nasheed.")
        if nasheed.protected_ranges:
            raise ValueError(f"{nasheed.name} holds protected recitation; a recitation is never a background.")
        track = next((item for item in project.tracks if item.kind == "Audio" and item.name == BACKGROUND_TRACK),
                     None)
        if track is None:
            track = Track(new_id(), BACKGROUND_TRACK, "Audio")
            project.tracks.append(track)
        self._unlocked(project, track.id)
        project.clips = [clip for clip in project.clips if clip.track_id != track.id]
        clips = _background_clips(project, nasheed, ends, float(under_speech_db), track.id)
        if not clips:
            raise ValueError("There is no time for the nasheed: the talk is empty, all recitation, or no phrase end "
                             "of the nasheed fits.")
        project.clips += clips
        notes = []
        if not ends:
            notes.append("The nasheed's phrase ends are not known, so it is only played whole and looped at its end "
                         "(never cut inside a phrase); where it does not fit whole it stays silent.")
        if not is_long_talk(project, track.id):
            notes.append("This is not a long Islamic talk (10 minutes or more); Fit Nasheed may suit it better.")
        paused = sum(1 for low, high in recitation_spans(project) if low < talk_end(project, track.id))
        return {"track_id": track.id, "clips": len(clips), "paused": paused, "level_db": float(under_speech_db),
                "notes": notes}
    return self._change(change)


def _talk_key(project, track_id: str) -> tuple:
    """What the background nasheed's layout depends on: the other clips' places and the protected ranges."""
    clips = tuple((clip.track_id, clip.source_id, clip.start_ms, clip.duration_ms, clip.in_ms, clip.speed,
                   clip.enabled, clip.sound, clip.parent_id) for clip in project.clips if clip.track_id != track_id)
    ranges = tuple((source.id, tuple(map(tuple, source.protected_ranges or ())), source.sound_type)
                   for source in project.sources)
    return clips, ranges, tuple((track.id, track.muted) for track in project.tracks)


def keep_background(editor, before, after) -> None:
    """Editor.background_keeper (attach): after a change of the TALK, the background nasheed is laid again in the
    same change (so in the same undo step) - its pauses follow the recitation, its level the speech. A change of
    the nasheed's own clips (the owner's hand, or lay_background_nasheed) is left as it is. Nothing happens in a
    project without the Background Nasheed track."""
    track = next((item for item in after.tracks if item.kind == "Audio" and item.name == BACKGROUND_TRACK), None)
    if track is None or track.locked:
        return
    mine = [clip for clip in after.clips if clip.track_id == track.id]
    if not mine or len({clip.source_id for clip in mine}) != 1:
        return
    if [clip for clip in before.clips if clip.track_id == track.id] != mine:
        return
    if _talk_key(before, track.id) == _talk_key(after, track.id):
        return
    source = after.source(mine[0].source_id)
    known = (getattr(editor, "nasheed_phrase_ends", None) or {}).get(source.path)
    # Without measured phrase ends, the cut points the layout already uses are phrase ends too.
    ends = known if known is not None else [edge for clip in mine
                                            for edge in (clip.in_ms, clip.in_ms + clip.duration_ms)]
    levels = [key[1] for clip in mine for key in clip.volume_keys if MUTE_DB < key[1] < 0]
    level = min(levels) if levels else BACKGROUND_UNDER_SPEECH_DB
    original = list(after.clips)
    after.clips = [clip for clip in original if clip.track_id != track.id]
    try:
        clips = _background_clips(after, source, ends, float(level), track.id)
    except ValueError:  # The talk changes too often: the old layout stays; the rule check will say so.
        clips = []
    shape = [(clip.start_ms, clip.in_ms, clip.duration_ms, clip.volume_keys) for clip in clips]
    if not clips or shape == [(clip.start_ms, clip.in_ms, clip.duration_ms, clip.volume_keys) for clip in mine]:
        after.clips = original  # Already up to date (the same clips, ids kept), or nothing fits any more.
        return
    after.clips += clips


METHODS = {"lay_background_nasheed": lay_background_nasheed}


def attach(editor_class) -> None:
    """Give the Editor audio.background_nasheed, its ``nasheed_phrase_ends`` ({path: phrase ends}, None until the
    window or the command gives some) and the ``background_keeper`` that keeps the layout up to date."""
    if "nasheed_phrase_ends" not in editor_class.__dict__:
        editor_class.nasheed_phrase_ends = None
    if getattr(editor_class, "background_keeper", None) is None:
        editor_class.background_keeper = staticmethod(keep_background)
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["NasheedLibrary", "BACKGROUND_TRACK", "BACKGROUND_UNDER_SPEECH_DB", "CANDIDATE_SOURCES",
           "DEFAULT_UNDER_SPEECH_DB", "ISLAMIC_MODES", "LONG_TALK_MS", "MUSIC_WARNING", "MUTED_DB", "MUTE_DB",
           "OWNER_SOURCE", "UNDER_SPEECH_PRESETS", "VOICES", "attach", "background_pieces", "checked_provenance",
           "is_islamic", "is_long_talk", "islamic_goal", "keep_background", "lay_background_nasheed",
           "level_plan", "licence_check", "loudest_db", "measure_phrase_ends", "music_warning", "nasheed_keys",
           "ordinary_music", "phrase_ends", "recitation_spans", "speech_spans", "talk_end"]
