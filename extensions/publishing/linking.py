"""Internal linking between the owner's own videos (combined report of 13 November 2026, ranks 17 and 18; report 06
section 2.3, report 04 section 2.9 "Release Kit"). No Qt.

What it keeps (``<data_dir>/links.json``, one record per sequence of a project, ``LinkStore``):

- what was made from what: a Short (or any shorter sequence) cut from a longer one in the same project, found from
  the clips themselves (``derive``: the same media at one constant time offset - Find Shorts' make_short copies the
  main edit and removes what is before and after the Short, so the Short's 0:00 is ``start_ms`` in the long one);
- the owner's choices per video: a series (name, part, "add to a YouTube playlist"), the video's language (until he
  sets one: the first title language chosen at the video's start, R14 - ``video_languages``), titles and
  descriptions in other languages (YouTube localizations: Urdu, Arabic, English - no Hindi until the owner says,
  question 14), "upload my captions as a caption track", translated caption files (sent only with the owner's tick
  "I checked this translation"), and "add the links to my older videos";
- what was published: each video's YouTube id, link, title and the offset of its export.

What it gives the publisher (publishing.py calls it):

- ``description_lines``: "Full Bayan: <link>&t=<start>s" in a Short once the long video is on YouTube; the long
  video's "Short clips of this Bayan:" list; "Previous part" / "Next part" / the playlist of a series;
- ``findings``: reminders (never blocking): "publish the long video first" when a Short of an unpublished talk is
  checked, the YouTube Studio checklist (end screen, card, pinned comment, related video - not settable by the API,
  report 06), what the extras cost in YouTube's daily units (platforms.YOUTUBE_RULES);
- ``after_upload``: the record of the upload, the series playlist (playlists.insert / playlistItems.insert, only when
  ticked), the caption tracks (captions.insert), the new line added to the older linked videos' descriptions
  (videos.list + videos.update, only lines that are missing; the owner's own Studio edits are kept). Each needs
  YouTube's youtube.force-ssl permission (asked at the next sign-in once the owner ticks one of them, question 10);
  without it the step becomes a Studio checklist line. A failure there never undoes the upload: it is a note.
"""

from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import threading
import uuid

HERE = Path(__file__).resolve().parent
PACKAGE = "cutroom_extension_publishing"


def _load_sibling(name: str):
    full = f"{PACKAGE}.{name}"
    module = sys.modules.get(full)
    path = HERE / f"{name}.py"
    if module is not None and getattr(module, "__file__", "") == str(path):
        return module
    spec = importlib.util.spec_from_file_location(full, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing from the Publishing package.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


platforms = _load_sibling("platforms")
checks = _load_sibling("checks")
PublishError = platforms.PublishError

FORMAT = "cutroom-publish-links"
FULL_LABEL = "Full Bayan"                      # The owner's word for the long talk a Short comes from.
SHORTS_HEADING = "Short clips of this Bayan:"
# The languages of titles, descriptions and caption tracks (owner question 14: Urdu, English, Arabic; no Hindi until
# he says). YouTube's language codes.
LANGUAGES = {"ur": "Urdu", "ar": "Arabic", "en": "English"}
OPTIONS = {"series": "", "part": 0, "playlist": False, "language": "", "localizations": {}, "captions": False,
           "tracks": [], "update_linked": True}
CAPTION_SUFFIXES = (".srt", ".vtt")
CARD_AT_MS = 15_000            # The card to the previous part, near the start of the next one.
MIN_SHARE = 0.6                # A derived sequence: at least 60 % of its media sits in the longer one at one offset.
MIN_PARENT_RATIO = 1.2         # ... which is at least 1.2 times as long.
OFFSET_STEP_MS = 100
MAX_UPDATES = 10               # Older videos changed after one upload (50 units each: quota).
MAX_SERIES = 100
MAX_PART = 999
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def key(project_id: str, sequence: str) -> str:
    return f"{project_id}::{sequence}"


def watch_url(video_id: str, start_ms: int = 0) -> str:
    """A YouTube watch link; from a time (whole seconds) when it is one second or more in."""
    seconds = max(0, int(start_ms or 0)) // 1000
    return f"https://www.youtube.com/watch?v={video_id}" + (f"&t={seconds}s" if seconds else "")


def shorts_url(video_id: str) -> str:
    return f"https://www.youtube.com/shorts/{video_id}"


def playlist_url(playlist_id: str) -> str:
    return f"https://www.youtube.com/playlist?list={playlist_id}"


def full_line(video_id: str, start_ms: int) -> str:
    return f"{FULL_LABEL}: {watch_url(video_id, start_ms)}"


def video_languages(view, project_id: str) -> dict:
    """The languages the owner chose for this video's titles and captions (his answer R14: asked at the video's
    start with its Local / Paid / Mixed mode): {"title": [codes], "caption": [codes]}, the first the main one. The
    core keeps them in <data>/ai/budgets (ai_budget.VideoLedger); this extension's data folder is
    <data>/extensions-data/<id>. Empty lists when none are stored, for a fixture, or outside the app's folders - the
    old behaviour then holds (the transcript's language, no default video language)."""
    empty = {"title": [], "caption": []}
    folder = Path(getattr(view, "data_dir", "") or ".")
    if not project_id or getattr(view, "fixture", False) or folder.parent.name != "extensions-data":
        return empty
    try:
        import ai_budget
        record = ai_budget.VideoLedger(folder.parent.parent).read(project_id)
    except (ImportError, OSError, ValueError):
        return empty
    return {kind: [code for code in record.get(f"{kind}_languages") or [] if code in LANGUAGES] for kind in empty}


# ----------------------------------------------------------------------------- what was made from what
def _get(clip, name: str, default=None):
    return clip.get(name, default) if isinstance(clip, dict) else getattr(clip, name, default)


def _media_rows(project, clips) -> list[tuple]:
    """(source id, start_ms, in_ms, duration_ms, speed) of the clips that show or play a media file (titles,
    captions and other graphics are copied per sequence, so they say nothing about where a clip came from)."""
    rows = []
    for clip in clips or []:
        if _get(clip, "is_group", False) or not _get(clip, "enabled", True):
            continue
        source_id = str(_get(clip, "source_id", "") or "")
        try:
            source = project.source(source_id)
        except Exception:  # noqa: BLE001 - a clip whose source is gone is simply not counted
            continue
        if getattr(source, "graphic", None) is not None or getattr(source, "media_type", "") == "Graphic":
            continue
        if not str(getattr(source, "path", "") or ""):
            continue
        duration = int(_get(clip, "duration_ms", 0) or 0)
        speed = float(_get(clip, "speed", 1.0) or 1.0)
        if duration > 0 and speed > 0:
            rows.append((source_id, int(_get(clip, "start_ms", 0) or 0), int(_get(clip, "in_ms", 0) or 0),
                         duration, speed))
    return rows


def sequences_of(project) -> dict[str, dict]:
    """Every sequence of the project: {name: {"rows", "duration_ms", "width", "height"}}."""
    active = str(getattr(project, "sequence_name", "") or "")
    names = list(getattr(project, "sequence_names", None) or [active])
    found = {}
    for name in names:
        if name == active:
            clips, width, height = project.clips, project.width, project.height
        else:
            record = (getattr(project, "other_sequences", None) or {}).get(name)
            if not isinstance(record, dict):
                continue
            clips = record.get("clips", [])
            width, height = record.get("width", project.width), record.get("height", project.height)
        every = [(int(_get(clip, "start_ms", 0) or 0) + int(_get(clip, "duration_ms", 0) or 0)) for clip in clips or []]
        found[name] = {"rows": _media_rows(project, clips), "duration_ms": max(every, default=0),
                       "width": int(width or 0), "height": int(height or 0)}
    return found


def best_offset(child_rows, parent_rows) -> tuple[int, int]:
    """(the time offset most of the child's media has in the parent, how many ms of media agree on it)."""
    votes: dict[int, int] = defaultdict(int)
    for source, c_start, c_in, c_duration, c_speed in child_rows:
        c_end = c_in + c_duration * c_speed
        for p_source, p_start, p_in, p_duration, p_speed in parent_rows:
            if p_source != source:
                continue
            low, high = max(c_in, p_in), min(c_end, p_in + p_duration * p_speed)
            if high <= low:
                continue
            offset = (p_start + (low - p_in) / p_speed) - (c_start + (low - c_in) / c_speed)
            votes[int(round(offset / OFFSET_STEP_MS)) * OFFSET_STEP_MS] += int((high - low) / c_speed)
    if not votes:
        return 0, 0
    offset = max(votes, key=lambda item: (votes[item], -abs(item)))
    return offset, votes[offset]


def derive(project) -> dict[str, dict]:
    """{sequence: {"parent", "start_ms", "end_ms"}} for each sequence made from a longer one of the same project
    (the longest such one when there are several: a Short of a part of a talk links the whole talk)."""
    sequences = sequences_of(project)
    found = {}
    for name, child in sequences.items():
        total = sum(row[3] for row in child["rows"])
        if total <= 0:
            continue
        best = None
        for other, parent in sequences.items():
            if other == name or parent["duration_ms"] < child["duration_ms"] * MIN_PARENT_RATIO:
                continue
            offset, weight = best_offset(child["rows"], parent["rows"])
            if weight < total * MIN_SHARE:
                continue
            if best is None or parent["duration_ms"] > best[2]:
                best = (other, offset, parent["duration_ms"])
        if best is not None:
            start = max(0, int(best[1]))
            found[name] = {"parent": best[0], "start_ms": start, "end_ms": start + int(child["duration_ms"])}
    return found


def _kind(record: dict, has_children: bool) -> str:
    if record.get("parent"):
        width, height = int(record.get("width") or 0), int(record.get("height") or 0)
        short = width and height and height >= width and \
            0 < int(record.get("duration_ms") or 0) <= platforms.YOUTUBE_RULES["shorts_ms"]
        return "short" if short else "clip"
    return "long" if has_children else "video"


# ----------------------------------------------------------------------------- the store
def _blank(project_id: str, sequence: str) -> dict:
    return {"project_id": project_id, "project": "", "sequence": sequence, "kind": "video", "parent": "",
            "start_ms": 0, "end_ms": 0, "duration_ms": 0, "width": 0, "height": 0, "options": deepcopy(OPTIONS),
            "published": {}, "updated": ""}


class LinkStore:
    """links.json in the extension's data folder, written atomically, one lock per file."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "links.json"
        name = os.path.normcase(str(self.path))
        with _LOCKS_GUARD:
            self.lock = _LOCKS.setdefault(name, threading.RLock())

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("videos"), dict):
            return {}
        return {name: value for name, value in data["videos"].items() if isinstance(value, dict)}

    def _write(self, videos: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".links.{uuid.uuid4().hex[:8]}.tmp")
        try:
            temporary.write_text(json.dumps({"format": FORMAT, "version": 1, "videos": videos}, indent=1,
                                            ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            raise PublishError(f"The links between your videos could not be saved ({error}); check the free disk "
                               "space.") from error
        finally:
            temporary.unlink(missing_ok=True)

    def all(self) -> dict:
        with self.lock:
            return {name: {**_blank(value.get("project_id", ""), value.get("sequence", "")), **value}
                    for name, value in self._read().items()}

    def get(self, project_id: str, sequence: str) -> dict:
        return self.all().get(key(project_id, sequence)) or _blank(project_id, sequence)

    def change(self, function) -> dict:
        """``function(videos)`` changes the records in place (under the lock); they are saved and returned."""
        with self.lock:
            videos = self.all()
            function(videos)
            self._write(videos)
            return deepcopy(videos)


# ----------------------------------------------------------------------------- the linker
class Linker:
    """The links of the publisher ``pub`` (publishing.Publisher): views, settings and the platforms come from it."""

    def __init__(self, pub):
        self.pub = pub
        # The platforms module of the publisher that uses this linker: its platform objects raise ITS PublishError
        # and NotFound, and its callers catch those. After a fresh load (main.load_module after an update, or
        # tests that load the package twice) this module's own ``platforms`` may be another copy of the file.
        defined = getattr(getattr(type(pub), "__init__", None), "__globals__", None) or {}
        self.errors = defined.get("platforms") or platforms

    def store(self, view) -> LinkStore:
        return LinkStore(view.data_dir)

    # -- the record of a project (UI thread: the project is read) ---------------------------------------
    def sync(self, view, project, project_id: str) -> dict:
        """Each sequence's record from the project now: its shape, length and what it was made from. The owner's
        choices and the published records stay. Returns {sequence: record} of this project."""
        project_id = str(project_id or "")
        found = derive(project)
        shapes = sequences_of(project)
        name = str(getattr(project, "name", "") or "")

        def apply(videos):
            for sequence, shape in shapes.items():
                record = videos.setdefault(key(project_id, sequence), _blank(project_id, sequence))
                record.update(project=name, duration_ms=shape["duration_ms"], width=shape["width"],
                              height=shape["height"], updated=_now())
                made = found.get(sequence)
                if made is not None:
                    record.update(parent=made["parent"], start_ms=made["start_ms"], end_ms=made["end_ms"])
                elif not record.get("published"):   # A published video keeps the link it was published with.
                    record.update(parent="", start_ms=0, end_ms=0)
            parents = {record["parent"] for record in videos.values()
                       if record.get("project_id") == project_id and record.get("parent")}
            for record in videos.values():
                if record.get("project_id") == project_id:
                    record["kind"] = _kind(record, record.get("sequence") in parents)
        videos = self.store(view).change(apply)
        return {record["sequence"]: record for record in videos.values() if record.get("project_id") == project_id}

    def snapshot(self, view, project, project_id: str, sequence: str) -> dict:
        """What a package keeps of its video's links (the derivation and the owner's choices, as approved)."""
        records = self.sync(view, project, project_id)
        record = records.get(sequence) or _blank(project_id, sequence)
        found = {name: deepcopy(record.get(name)) for name in ("project_id", "sequence", "kind", "parent", "start_ms",
                                                              "end_ms", "options")}
        found["options"] = self._default_language(view, project_id, found["options"])
        return found

    @staticmethod
    def _default_language(view, project_id: str, options) -> dict:
        """``options`` with the video's language: the owner's own choice here, else the first of the title
        languages chosen at the video's start (R14: YouTube's default language of the title and description)."""
        options = dict(options or {})
        if not str(options.get("language") or ""):
            titles = video_languages(view, project_id)["title"]
            if titles:
                options["language"] = titles[0]
        return options

    def summary(self, view, project, project_id: str, sequence: str) -> dict:
        """The composer's view of this video: the owner's choices and a sentence about its links."""
        records = self.sync(view, project, project_id)
        record = records.get(sequence) or _blank(project_id, sequence)
        children = sorted((item for item in records.values() if item.get("parent") == sequence),
                          key=lambda item: int(item.get("start_ms") or 0))
        words = []
        if record.get("parent"):
            what = "a Short" if record.get("kind") == "short" else "a part"
            words.append(f"This video is {what} of '{record['parent']}' from {checks.clock(record['start_ms'])}: "
                         f"its description links the {FULL_LABEL.lower()} once that is on YouTube.")
        if children:
            words.append(f"{len(children)} video(s) were made from this one; their links go into its description "
                         "when they are on YouTube.")
        if not words:
            words.append("No Short was made from this video, and it was not made from another one.")
        options = {**deepcopy(OPTIONS), **deepcopy(record.get("options") or {})}
        options = self._default_language(view, project_id, options)
        return {"options": options, "words": " ".join(words),
                "kind": record.get("kind", "video"), "parent": record.get("parent", ""),
                "start_ms": int(record.get("start_ms") or 0), "children": [item["sequence"] for item in children]}

    def set_options(self, view, project_id: str, sequence: str, values: dict) -> dict:
        """The owner's choices for one video (the composer's Save). Refused with a sentence when one is wrong."""
        try:
            clean = self.clean_options(values)
        except PublishError as error:   # As the publisher's own error class (see __init__).
            raise self.errors.PublishError(str(error)) from error
        records = self.store(view).all()
        if clean["series"] and not clean["part"]:
            same = [int((item.get("options") or {}).get("part") or 0) for name, item in records.items()
                    if name != key(project_id, sequence) and
                    str((item.get("options") or {}).get("series") or "").casefold() == clean["series"].casefold()]
            clean["part"] = max(same, default=0) + 1
        record = records.get(key(project_id, sequence)) or _blank(project_id, sequence)
        if clean["playlist"] or clean["captions"] or clean["tracks"] or \
                (clean["update_linked"] and (record.get("parent") or clean["series"] or record.get("kind") == "long")):
            # Playlists, caption tracks and description links need youtube.force-ssl: asked at the next sign-in.
            settings = self.pub.api.settings
            if not settings.get("youtube_manage"):
                settings.set("youtube_manage", True)

        def apply(videos):
            stored = videos.setdefault(key(project_id, sequence), _blank(project_id, sequence))
            stored["options"] = deepcopy(clean)
            stored["updated"] = _now()
        self.store(view).change(apply)
        return deepcopy(clean)

    @staticmethod
    def clean_options(values: dict) -> dict:
        values = dict(values or {})
        unknown = sorted(set(values) - set(OPTIONS))
        if unknown:
            raise PublishError(f"Unknown link choice(s): {', '.join(unknown)}.")
        clean = {**deepcopy(OPTIONS), **deepcopy(values)}
        clean["series"] = re.sub(r"\s+", " ", str(clean["series"] or "")).strip()
        if len(clean["series"]) > MAX_SERIES:
            raise PublishError(f"A series name is at most {MAX_SERIES} characters (it becomes the playlist's name).")
        try:
            clean["part"] = int(clean["part"] or 0)
        except (TypeError, ValueError) as error:
            raise PublishError("The part number is a whole number (0: the next one).") from error
        if not 0 <= clean["part"] <= MAX_PART:
            raise PublishError(f"The part number is between 1 and {MAX_PART} (0: the next one).")
        for name in ("playlist", "captions", "update_linked"):
            clean[name] = bool(clean[name])
        if clean["playlist"] and not clean["series"]:
            raise PublishError("A playlist is made for a series: enter the series name first.")
        clean["language"] = str(clean["language"] or "").strip()
        if clean["language"] and clean["language"] not in LANGUAGES:
            raise PublishError(f"The video's language is one of {', '.join(LANGUAGES.values())}.")
        localized = {}
        for language, texts in dict(clean["localizations"] or {}).items():
            if language not in LANGUAGES:
                raise PublishError(f"Titles in other languages are in {', '.join(LANGUAGES.values())}, not "
                                   f"'{language}'.")
            texts = texts if isinstance(texts, dict) else {}
            title = re.sub(r"\s+", " ", str(texts.get("title") or "")).strip()
            description = str(texts.get("description") or "").strip()
            if not title and not description:
                continue
            if not title:
                raise PublishError(f"The {LANGUAGES[language]} description needs a {LANGUAGES[language]} title too.")
            limits = platforms.YouTube.LIMITS
            if len(title) > limits["title"]:
                raise PublishError(f"The {LANGUAGES[language]} title is longer than YouTube's {limits['title']} "
                                   "characters.")
            if len(description) > limits["description"]:
                raise PublishError(f"The {LANGUAGES[language]} description is longer than YouTube's "
                                   f"{limits['description']:,} characters.")
            if language != clean["language"]:      # The video's own language is the main title.
                localized[language] = {"title": title, "description": description}
        clean["localizations"] = localized
        tracks = []
        for track in list(clean["tracks"] or []):
            track = track if isinstance(track, dict) else {}
            path, language = str(track.get("path") or "").strip(), str(track.get("language") or "").strip()
            if not path:   # No file: the tick is for the timeline's translated track in that language.
                if language in LANGUAGES and track.get("checked"):
                    tracks.append({"path": "", "language": language, "checked": True})
                continue
            if language not in LANGUAGES:
                raise PublishError(f"Choose the language of the caption file {Path(path).name}.")
            if Path(path).suffix.lower() not in CAPTION_SUFFIXES:
                raise PublishError("A caption file is an SRT or a VTT file (Captions > Export captions writes "
                                   "them).")
            tracks.append({"path": path, "language": language, "checked": bool(track.get("checked"))})
        clean["tracks"] = tracks
        if (localized or clean["captions"] or tracks) and not clean["language"]:
            raise PublishError("Choose the video's language first: caption tracks and titles in other languages "
                               "need it.")
        return clean

    # -- reading the records (any thread: the data file only) ------------------------------------------
    def _records(self, view) -> dict:
        return self.store(view).all()

    @staticmethod
    def _youtube(record: dict | None) -> dict:
        published = (record or {}).get("published") or {}
        found = published.get("youtube") or {}
        return found if found.get("video_id") else {}

    def _parent(self, records: dict, link: dict) -> dict | None:
        if not link.get("parent"):
            return None
        return records.get(key(link.get("project_id", ""), link["parent"]))

    def _children(self, records: dict, link: dict) -> list[dict]:
        sequence, project_id = link.get("sequence", ""), link.get("project_id", "")
        return sorted((item for item in records.values() if item.get("project_id") == project_id
                       and item.get("parent") == sequence and item.get("sequence") != sequence),
                      key=lambda item: int(item.get("start_ms") or 0))

    def _series(self, records: dict, link: dict) -> tuple[dict | None, dict | None]:
        """(the published part before this one, the published part after it) of the video's series."""
        options = link.get("options") or {}
        name, part = str(options.get("series") or "").casefold(), int(options.get("part") or 0)
        if not name or not part:
            return None, None
        me = key(link.get("project_id", ""), link.get("sequence", ""))
        same = [item for record_key, item in records.items() if record_key != me and self._youtube(item)
                and str((item.get("options") or {}).get("series") or "").casefold() == name
                and int((item.get("options") or {}).get("part") or 0)]
        before = [item for item in same if int(item["options"]["part"]) < part]
        after = [item for item in same if int(item["options"]["part"]) > part]
        return (max(before, key=lambda item: int(item["options"]["part"])) if before else None,
                min(after, key=lambda item: int(item["options"]["part"])) if after else None)

    def _playlist_id(self, link: dict, channel: str = "") -> str:
        series = str((link.get("options") or {}).get("series") or "").casefold()
        known = self.pub.api.settings.get("playlists", {}) or {}
        found = (known.get(channel) or {}) if channel else {}
        if not found and not channel:
            found = next((items for items in known.values() if isinstance(items, dict) and series in items), {})
        return str((found or {}).get(series, "") or "") if series else ""

    @staticmethod
    def _url(record: dict) -> str:
        found = Linker._youtube(record)
        return shorts_url(found["video_id"]) if record.get("kind") == "short" else watch_url(found["video_id"])

    @staticmethod
    def _title(record: dict) -> str:
        return str(Linker._youtube(record).get("title") or record.get("sequence") or "video")

    @staticmethod
    def _start_in(parent: dict, child: dict) -> int:
        """The child's start in the published parent (the parent's export may have begun at its In point)."""
        return int(child.get("start_ms") or 0) - int(Linker._youtube(parent).get("offset_ms") or 0)

    def description_lines(self, view, package: dict) -> list[str]:
        """The lines this video's YouTube description gets now ("" lines separate the blocks)."""
        link = package.get("link") or {}
        if not link or package.get("platform") != "youtube":
            return []
        records = self._records(view)
        blocks = []
        parent = self._parent(records, link)
        if parent is not None and self._youtube(parent):
            blocks.append([full_line(self._youtube(parent)["video_id"], self._start_in(parent, link))])
        options = link.get("options") or {}
        if options.get("series"):
            block = [f"Series: {options['series']}" + (f" - part {options['part']}" if options.get("part") else "")]
            before, after = self._series(records, link)
            if before is not None:
                block.append(f"Previous part: {self._title(before)}: {self._url(before)}")
            if after is not None:
                block.append(f"Next part: {self._title(after)}: {self._url(after)}")
            playlist = self._playlist_id(link, str(package.get("channel") or ""))
            if playlist:
                block.append(f"All parts: {playlist_url(playlist)}")
            blocks.append(block)
        published = [item for item in self._children(records, link) if self._youtube(item)]
        if published:
            blocks.append([SHORTS_HEADING] + [f"- {self._title(item)}: {self._url(item)}" for item in published])
        lines = []
        for block in blocks:
            lines += ([""] if lines else []) + block
        return lines

    @staticmethod
    def localizations(package: dict, lines: list[str]) -> tuple[dict, str]:
        """(YouTube's localizations with the link lines under each description, the video's language)."""
        options = (package.get("link") or {}).get("options") or {}
        language = str(options.get("language") or "")
        found = {}
        for code, texts in dict(options.get("localizations") or {}).items():
            if code == language or not str((texts or {}).get("title") or "").strip():
                continue
            text = "\n\n".join(part for part in (str(texts.get("description") or "").strip(),
                                                 "\n".join(lines).strip()) if part)
            found[code] = {"title": str(texts["title"]).strip(), "description": text}
        return found, language

    def add_localizations(self, view, package: dict, written: dict) -> dict:
        """The titles and descriptions an AI model wrote in the video's other title languages (R14; ``written``:
        {code: {"title", "description"}}) kept as its YouTube localizations: in the package's link (what is
        uploaded) and in the video's links record, where the composer shows them under Titles in other languages
        for the owner to read and change. A language he filled in himself keeps his words; the video's own language
        is the main title, never a localization. Returns the package's new link ({} stays {})."""
        link = deepcopy(package.get("link") or {})
        options = dict(link.get("options") or {})
        language = str(options.get("language") or "")
        if not link or not language:
            return link

        def merged(localized: dict) -> dict:
            localized = dict(localized or {})
            for code, texts in (written or {}).items():
                title = re.sub(r"\s+", " ", str((texts or {}).get("title") or "")).strip()
                if code in LANGUAGES and code != language and title and \
                        not str((localized.get(code) or {}).get("title") or "").strip():
                    localized[code] = {"title": title, "description": str(texts.get("description") or "").strip()}
            return localized
        options["localizations"] = merged(options.get("localizations"))
        link["options"] = options
        project_id, sequence = str(link.get("project_id") or ""), str(link.get("sequence") or "")

        def apply(videos):
            stored = videos.setdefault(key(project_id, sequence), _blank(project_id, sequence))
            kept = {**deepcopy(OPTIONS), **deepcopy(stored.get("options") or {})}
            if kept["language"] in ("", language):
                kept["language"] = language
                kept["localizations"] = merged(kept["localizations"])
                stored["options"] = kept
                stored["updated"] = _now()
        self.store(view).change(apply)
        return link

    # -- the checks' reminders and the Studio checklist ----------------------------------------------
    def checklist(self, view, package: dict) -> list[str]:
        """What only YouTube Studio can do for this video, as lines the owner copies (report 06 section 2.3: end
        screens, cards, the Shorts' related video and pinned comments have no API)."""
        link = package.get("link") or {}
        if not link or package.get("platform") != "youtube":
            return []
        records = self._records(view)
        lines = []
        parent = self._parent(records, link)
        if parent is not None and self._youtube(parent):
            full = full_line(self._youtube(parent)["video_id"], self._start_in(parent, link))
            parent_url = watch_url(self._youtube(parent)["video_id"])
            if link.get("kind") == "short":
                lines.append(f"Set this Short's Related video to the {FULL_LABEL.lower()}: {parent_url}")
            else:
                lines.append(f"Set the end screen: link the {FULL_LABEL.lower()} ({parent_url}).")
            lines.append(f"Post this comment and pin it: {full}")
        options = link.get("options") or {}
        if options.get("series"):
            before, _after = self._series(records, link)
            if before is not None:
                lines.append(f"Add a card at {checks.clock(CARD_AT_MS)} to part {before['options']['part']}: "
                             f"{self._title(before)} ({self._url(before)}).")
            playlist = self._playlist_id(link, str(package.get("channel") or ""))
            if playlist or options.get("playlist"):
                where = f" ({playlist_url(playlist)})" if playlist else ""
                lines.append(f"Set the end screen: link the playlist '{options['series']}'{where}.")
        published = [item for item in self._children(records, link) if self._youtube(item)]
        if published and link.get("kind") != "short":
            lines.append(f"Post this comment and pin it: {SHORTS_HEADING} " +
                         " ".join(self._url(item) for item in published[:3]))
        return lines

    def _updates(self, records: dict, link: dict, video_id: str, title: str, kind: str, offset_ms: int,
                 own_channel: str) -> list[tuple[dict, list[str]]]:
        """The older published videos that get a line now this one is on YouTube: (record, lines)."""
        if not (link.get("options") or {}).get("update_linked", True):
            return []
        mine = shorts_url(video_id) if kind == "short" else watch_url(video_id)
        found = []
        parent = self._parent(records, link)
        if parent is not None and self._youtube(parent):
            found.append((parent, [SHORTS_HEADING, f"- {title}: {mine}"]))
        for child in self._children(records, link):
            if self._youtube(child):
                start = int(child.get("start_ms") or 0) - int(offset_ms or 0)
                found.append((child, [full_line(video_id, start)]))
        before, _after = self._series(records, link)
        if before is not None:
            found.append((before, [f"Next part: {title}: {mine}"]))
        return found[:MAX_UPDATES]

    def planned_units(self, view, package: dict) -> int:
        """YouTube API units the extras of this upload use (playlist, caption tracks, description links); the
        upload itself has its own bucket (platforms.YOUTUBE_RULES)."""
        link = package.get("link") or {}
        if not link or package.get("platform") != "youtube":
            return 0
        costs = platforms.YOUTUBE_RULES["unit_costs"]
        options = link.get("options") or {}
        units = 0
        if options.get("playlist") and options.get("series"):
            units += costs["playlistItems.insert"]
            if not self._playlist_id(link, str(package.get("channel") or "")):
                units += costs["playlists.insert"]
        tracks, _held = self.caption_tracks(package)
        units += costs["captions.insert"] * len(tracks)
        updates = self._updates(self._records(view), link, "x", "x", str(link.get("kind") or ""),
                                int(package.get("offset_ms") or 0), str(package.get("channel") or ""))
        units += (costs["videos.list"] + costs["videos.update"]) * len(updates)
        return units

    def findings(self, view, package: dict) -> list[dict]:
        """Reminders for the approval (never blocking): publish the long video first, the Studio checklist, the
        links that go into the description, what the extras cost in YouTube's daily units."""
        link = package.get("link") or {}
        if not link or package.get("platform") != "youtube":
            return []
        records = self._records(view)
        found = []
        parent = self._parent(records, link)
        if parent is not None and not self._youtube(parent):
            what = "Short" if link.get("kind") == "short" else "part"
            later = ("; Cutroom adds it to this one when the full Bayan goes up" if
                     (link.get("options") or {}).get("update_linked", True) else "")
            seconds = max(0, int(link.get("start_ms") or 0)) // 1000
            found.append(self._reminder(
                "link_order", f"Publish the {FULL_LABEL.lower()} '{link['parent']}' first: once it is on YouTube, "
                f"this {what}'s description links to it ({FULL_LABEL}: ...&t={seconds}s). "
                f"Published now, the link is left out{later}.", "Publish the long video first, or go on: this is "
                "only a reminder."))
        lines = [line for line in self.description_lines(view, package) if line]
        if lines:
            found.append(self._reminder("links:description", "After the upload, check that the description shows "
                                        "these links: " + " | ".join(lines)))
        for number, line in enumerate(self.checklist(view, package), start=1):
            found.append(self._reminder(f"studio:{number}", line))
        _tracks, held = self.caption_tracks(package)
        for number, line in enumerate(held, start=1):
            found.append(self._reminder(f"captions:{number}", line))
        units = self.planned_units(view, package)
        if units:
            rules = platforms.YOUTUBE_RULES
            found.append(self._reminder("links:quota", f"Note: the playlist, caption tracks and description links "
                                        f"use about {units} of YouTube's {rules['units_per_day']:,} API units a day "
                                        f"(uploads have their own {rules['uploads_per_day']} a day)."))
        return found

    @staticmethod
    def _reminder(ident: str, message: str, fix: str = "") -> dict:
        item = checks.finding("linking", ident, message, fix or "No API does this: it is yours to do, or to skip.",
                              ok=True)
        item["reminder"] = True
        return item

    # -- caption tracks ------------------------------------------------------------------------------
    @staticmethod
    def _cues(package: dict, items=None) -> list[tuple[int, int, str]]:
        """The cues ``items`` ({"start_ms", "end_ms", "text"}; the package's mixed captions when None) on the
        export's time, cut to its length."""
        offset = int(package.get("offset_ms") or 0)
        duration = int(package.get("duration_ms") or 0)
        cues = []
        if items is None:
            items = (package.get("facts") or {}).get("captions") or []
        for item in items:
            text = str(item.get("text") or "").strip()
            start, end = int(item.get("start_ms") or 0) - offset, int(item.get("end_ms") or 0) - offset
            if not text or end <= 0 or (duration and start >= duration) or end <= start:
                continue
            cues.append((max(0, start), min(end, duration) if duration else end, text))
        return sorted(cues)

    @staticmethod
    def srt(cues) -> bytes:
        try:
            from subtitles import cues_to_sidecar
            return cues_to_sidecar(cues, "srt").encode("utf-8")
        except ImportError:
            pass

        def stamp(ms: int) -> str:
            hours, rest = divmod(int(ms), 3_600_000)
            minutes, rest = divmod(rest, 60_000)
            seconds, millis = divmod(rest, 1000)
            return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
        rows = []
        for number, (start, end, text) in enumerate(cues, start=1):
            rows += [str(number), f"{stamp(start)} --> {stamp(end)}", text, ""]
        return "\n".join(rows).encode("utf-8")

    @staticmethod
    def _timeline_tracks(package: dict) -> list[dict]:
        """The timeline's caption tracks each on its own, the original first (publishing's facts
        "caption_tracks"); a package made before they were kept has its captions as one original track."""
        facts = package.get("facts") or {}
        if "caption_tracks" in facts:
            return [dict(track) for track in facts.get("caption_tracks") or []]
        return [{"name": "Captions", "language": "", "translation": False, "cues": facts.get("captions") or []}]

    def caption_tracks(self, package: dict) -> tuple[list[dict], list[str]]:
        """(the caption tracks to send: {"language", "name", "data", "what"}, sentences for the ones held back).
        "Upload my captions" sends ONE track: the timeline's original caption track (the owner's words, Tanzil's
        verse text) in the video's language, never mixed with a translated track (caption_translate's
        "Captions (English)"...). A translation - a translated track on the timeline or a caption file in another
        language - is sent, each as its own track, only with the owner's tick "I checked this translation"."""
        options = (package.get("link") or {}).get("options") or {}
        language = str(options.get("language") or "")
        ticked = {str(track.get("language") or "") for track in options.get("tracks") or []
                  if not str(track.get("path") or "").strip() and track.get("checked")}
        tracks, held = [], []
        timeline = self._timeline_tracks(package) if options.get("captions") or ticked else []
        if options.get("captions"):
            original = next((track for track in timeline if not track.get("translation")), None)
            cues = self._cues(package, original["cues"]) if original is not None else []
            if not cues:
                where = ("no captions in the video's own language" if any(track.get("translation")
                                                                          for track in timeline) else "no captions")
                held.append(f"Upload my captions is ticked, but the timeline has {where}, so no caption track is "
                            "sent.")
            elif language in LANGUAGES:
                tracks.append({"language": language, "name": LANGUAGES[language], "data": self.srt(cues),
                               "what": "your captions"})
        for track in timeline:   # A translated track of the timeline: its own track, only when ticked.
            code = str(track.get("language") or "")
            if not track.get("translation") or code not in LANGUAGES or code == language:
                continue
            translated = self._cues(package, track.get("cues") or [])
            if not translated:
                continue
            if code not in ticked:
                held.append(f"The timeline's {LANGUAGES[code]} captions ({track.get('name', '')}) are a "
                            "translation: they are sent only after you tick 'I checked this translation' for "
                            f"{LANGUAGES[code]} (never Quran text translated by a machine).")
                continue
            tracks.append({"language": code, "name": LANGUAGES[code], "data": self.srt(translated),
                           "what": f"your {LANGUAGES[code]} captions"})
        present = {str(track.get("language") or "") for track in timeline if track.get("translation")}
        for code in sorted(code for code in ticked - present if code in LANGUAGES and code != language):
            held.append(f"'I checked this translation' is ticked for {LANGUAGES[code]}, but the timeline has no "
                        f"{LANGUAGES[code]} caption track and no file is chosen, so nothing in {LANGUAGES[code]} is "
                        "sent.")
        for track in options.get("tracks") or []:
            path, code = Path(str(track.get("path") or "")), str(track.get("language") or "")
            if code not in LANGUAGES or not str(track.get("path") or "").strip():
                continue
            if code != language and not track.get("checked"):
                held.append(f"The {LANGUAGES[code]} caption file {path.name} is a translation: it is sent only after "
                            "you tick 'I checked this translation' (never Quran text translated by a machine).")
                continue
            if not path.is_file():
                held.append(f"The caption file {path.name} is missing, so it is not sent.")
                continue
            tracks.append({"language": code, "name": LANGUAGES[code], "data": path.read_bytes(),
                           "what": f"the {LANGUAGES[code]} caption file"})
        return tracks, held

    # -- after the upload (a job: the data files and the network only) -------------------------------
    def after_upload(self, view, package: dict, result: dict, platform) -> dict:
        """The upload's record, then the extras the owner ticked: the playlist, the caption tracks, the line added
        to the older linked videos. Returns {"notes": [...], "checklist": [...]}; nothing here undoes the upload."""
        link = package.get("link") or {}
        video_id = str(result.get("id") or "")
        if not link or package.get("platform") != "youtube" or not video_id:
            return {"notes": [], "checklist": []}
        channel = str(package.get("channel") or "")
        title = str(package.get("title") or link.get("sequence") or "video")
        kind = str(link.get("kind") or "video")
        offset = int(package.get("offset_ms") or 0)
        records = self._records(view)
        updates = self._updates(records, link, video_id, title, kind, offset, channel)
        record_key = key(link.get("project_id", ""), link.get("sequence", ""))

        def apply(videos):
            record = videos.setdefault(record_key, _blank(link.get("project_id", ""), link.get("sequence", "")))
            for name in ("kind", "parent", "start_ms", "end_ms"):
                if link.get(name) not in (None, ""):
                    record[name] = deepcopy(link[name])
            record.setdefault("published", {})["youtube"] = {
                "video_id": video_id, "url": str(result.get("url") or watch_url(video_id)), "title": title,
                "offset_ms": offset, "privacy": str(result.get("privacy") or ""), "channel": channel, "at": _now()}
            record["updated"] = _now()
        self.store(view).change(apply)
        notes, todo = [], []
        options = link.get("options") or {}
        allowed = platform.can_manage(channel) if hasattr(platform, "can_manage") else None
        permission = ("YouTube has not given Cutroom the permission to manage your videos yet (youtube.force-ssl): "
                      "sign in to YouTube again in the Publish panel's Accounts.")
        if options.get("playlist") and options.get("series"):
            if allowed is False:
                notes.append(f"Not added to the playlist '{options['series']}': {permission}")
                todo.append(f"Add this video to the playlist '{options['series']}'.")
            else:
                notes.append(self._add_to_playlist(platform, package, link, video_id, todo))
        tracks, held = self.caption_tracks(package)
        notes += held
        for track in tracks:
            what = track["what"][:1].upper() + track["what"][1:]   # "Your English captions" (not "english").
            if allowed is False:
                notes.append(f"{what} were not sent as a caption track: {permission}")
                todo.append(f"Upload {track['what']} as the {track['name']} caption track (Subtitles).")
                continue
            try:
                platform.insert_caption(channel, video_id, track["language"], track["name"], track["data"])
                notes.append(f"{what} went up as the {track['name']} caption track.")
            except ValueError as error:      # Any copy of PublishError (a ValueError); see __init__.
                notes.append(f"{what} were not sent as a caption track ({error}).")
                todo.append(f"Upload {track['what']} as the {track['name']} caption track (Subtitles).")
        for target, lines in updates:
            published = self._youtube(target)
            where = f"'{self._title(target)}' ({self._url(target)})"
            if allowed is False or (published.get("channel") and published["channel"] != channel
                                    and published["channel"] not in {item["id"] for item in platform.accounts()}):
                todo.append(f"Add to the description of {where}: " + " / ".join(lines))
                continue
            try:
                changed = platform.append_lines(published.get("channel") or channel, published["video_id"], lines)
                if changed:
                    notes.append(f"The description of {where} now links this video.")
            except ValueError as error:
                notes.append(f"The description of {where} was not changed ({error}).")
                todo.append(f"Add to the description of {where}: " + " / ".join(lines))
        if allowed is False and (updates or tracks or options.get("playlist")):
            notes.append(permission)
        return {"notes": [note for note in notes if note], "checklist": todo + self.checklist(view, package)}

    def _add_to_playlist(self, platform, package: dict, link: dict, video_id: str, todo: list) -> str:
        options = link.get("options") or {}
        series, channel = str(options["series"]), str(package.get("channel") or "")
        playlist = self._playlist_id(link, channel)
        privacy = "public" if package.get("schedule") else str(package.get("sent_privacy") or
                                                               package.get("privacy") or "private")
        made = ""
        try:
            for attempt in range(2):
                if not playlist:
                    playlist = platform.create_playlist(channel, series, privacy,
                                                        str(options.get("language") or ""))
                    self._keep_playlist(channel, series, playlist)
                    made = f" (made it: {privacy}; change that in YouTube Studio when you like)"
                try:
                    platform.add_to_playlist(channel, playlist, video_id)
                    break
                except (platforms.NotFound, self.errors.NotFound):
                    if attempt:
                        raise
                    playlist = ""            # The stored playlist was deleted in Studio: a new one.
        except ValueError as error:
            todo.append(f"Add this video to the playlist '{series}'.")
            return f"Not added to the playlist '{series}' ({error})."
        return f"Added to the playlist '{series}'{made}."

    def _keep_playlist(self, channel: str, series: str, playlist_id: str) -> None:
        settings = self.pub.api.settings
        known = deepcopy(settings.get("playlists", {}) or {})
        known.setdefault(channel, {})[series.casefold()] = playlist_id
        settings.set("playlists", known)


__all__ = ["CARD_AT_MS", "FULL_LABEL", "LANGUAGES", "LinkStore", "Linker", "OPTIONS", "SHORTS_HEADING", "best_offset",
           "derive", "full_line", "key", "playlist_url", "sequences_of", "shorts_url", "video_languages", "watch_url"]
