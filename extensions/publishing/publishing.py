"""The logic of the Publishing extension: no Qt widgets (docs/PUBLISHING.md).

Everything talks to Cutroom through the ``api`` object of Extension API v2 with the v2.2 rows of the contract
(``export``, ``analyze_loudness``, ``markers``, ``sequence``, ``transcript``, ``caption_texts``, ``spelling_flags``,
``frame``, ``open_url``) and ``secrets`` / ``settings`` / ``providers`` / ``dry_run`` / ``register_command``. The
platforms and the network live in platforms.py, the pre-publish checks in checks.py; this module adds:

- the package (``Package``: plain data in ``<data_dir>/packages.json``; the states draft / checked / exported /
  uploading / uploaded / failed) and its defaults from the project: the title from the project (or the sequence),
  chapters from the markers by YouTube's rules ("0:00 Intro" first, at least three, ascending, each 10 s or longer),
  the credits from the Asset Hub (``asset.credits``), the export target by the sequence's shape, hashtags (the Brand
  Kit's tags when it has them, #Shorts for a vertical YouTube video of 3 minutes or less);
- "Write with the model": a title, a description and tags from the transcript through ``api.providers.make
  ("publishing")`` (schema-held JSON; the provider is made on the UI thread by ``model_ready``);
- check, export (``api.export`` inside the job), upload (refused while a check fails unless the owner ticked
  "upload anyway" for that finding; never for the content policy), the queue (retry a failed one), the list;
- the four command-layer commands ``publish.prepare`` / ``publish.check`` / ``publish.upload`` / ``publish.list``
  with their examples on the fixture ``publishing``, and the install check ``run_self_check``.

Threads: what reads the open project (``prepare``, ``refresh``, ``chapters_text``, ``credits_text``,
``model_ready``) runs on the UI thread and is quick; the package keeps what the checks need (the project's facts,
the captions, the spelling flags, the transcript), so ``check``, ``publish``, ``retry`` and ``write_with_model``
on a worker thread read the package and the exported file only - the export itself goes through ``api.export``,
which the core runs safely from a job. Nothing is sent anywhere before the owner presses Export and Publish (the
panel's ``publish``); a command or a plan never uploads to an online platform a package the owner did not approve.

Command handlers act on the editor they are given: a fixture editor carries its own temporary data folder
(``editor.publishing_data``) and is read directly (a realized copy with real media for its small export); any other
editor is the host's, read through the api.
"""

from __future__ import annotations

import atexit
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import threading
import uuid

HERE = Path(__file__).resolve().parent
PACKAGE = "cutroom_extension_publishing"


def _load_sibling(name: str):
    """A sibling file of this package as ``cutroom_extension_publishing.<name>`` (shared with main.py's loader)."""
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


def _read_version() -> str:
    try:
        return (HERE / "VERSION").read_text(encoding="utf-8").strip() or "0.1.0"
    except OSError:
        return "0.1.0"


VERSION = _read_version()
USER_AGENT = f"CutroomLocal-Publishing/{VERSION}"
TASK = "publishing"                      # The extension's own model choice (api.providers) and consent.
PLATFORM_IDS = ("youtube", "tiktok", "instagram", "facebook", "folder")
PRIVACY = ("private", "unlisted", "public")
STATES = ("draft", "checked", "exported", "uploading", "uploaded", "written", "failed")
DONE_STATES = ("uploaded", "written")    # Sent, or written for the owner to post by hand (Instagram, Facebook).
RANGES = ("all", "in-out")
AI_MEDIA = ("auto", "yes", "no")   # checks.AI_MEDIA: the AI-made label automatic, or the owner's yes / no.
# export_dialog.EXPORT_TARGETS (the names and sizes; a test holds them in step with the core's table).
TARGETS = {"YouTube / web 1080p": (1920, 1080), "YouTube 4K": (3840, 2160),
           "Vertical 1080x1920 (Shorts / Reels / TikTok)": (1080, 1920), "Square 1080x1080": (1080, 1080),
           "Archive master (H.265, sequence size)": None, "Small review copy 720p": (1280, 720)}
LANDSCAPE, UHD, SQUARE = "YouTube / web 1080p", "YouTube 4K", "Square 1080x1080"
VERTICAL = "Vertical 1080x1920 (Shorts / Reels / TikTok)"
EXPORT_KEYS = ("width", "height", "quality", "codec", "fps")   # The extra settings a package may carry.
CHAPTER_MIN_MS = 10_000                  # YouTube: each chapter 10 seconds or longer...
CHAPTERS_MIN = 3                         # ... at least three, the first at 0:00.
MAX_TAGS = 30
MAX_TITLE = 300
MAX_DESCRIPTION = 20_000
TRANSCRIPT_CHARS = 6000
OPTIONS = ("title", "description", "tags", "hashtags", "privacy", "schedule", "target", "thumbnail_ms",
           "thumbnail_path", "channel", "made_for_kids", "range", "export", "ai_media")
FREE_TIER_NOTICE = ("Text sent to a free Gemini key (the transcript, for the title and the description) may be used "
                    "by Google to improve its products. Use a paid key, or Cutroom's local model, for private "
                    "material.")
WRITE_SYSTEM = ("You write the metadata of a video for YouTube or TikTok from its transcript. Answer with JSON only: "
                "{\"title\": \"...\", \"description\": \"...\", \"tags\": [\"...\"]}. The title: at most 90 "
                "characters, specific and honest, no words in capitals for effect. The description: two to five "
                "short paragraphs of plain text that say what the viewer learns or sees; no hashtags, no links, no "
                "chapters. Tags: 5 to 15 search words of one to three words each. Never use the characters < or >. "
                "Write in the language of the transcript.")
WRITE_SCHEMA = {"type": "object", "required": ["title", "description", "tags"],
                "properties": {"title": {"type": "string"}, "description": {"type": "string"},
                               "tags": {"type": "array", "items": {"type": "string"}}}}
# The fixture "publishing": the basic editor with a picture until 32 s, two markers (chapters with the 0:00 Intro),
# a caption whose text holds a misspelling its own memory knows, the playhead at 2 s, a small export.
FIXTURE_CAPTION = "Thanks for wacthing the demo"
FIXTURE_SPELLINGS = ({"wrong": ["wacthing"], "right": "watching"},)
FIXTURE_MARKERS = ((12000, "Part two"), (22000, "Part three"))
FIXTURE_EXPORT = {"width": 320, "height": 180, "quality": "Small File", "fps": 10}
# The prepared package of the command examples ("@package") is an In / Out package of these two seconds (the
# misspelt caption over the talk): publish.upload exports 2 s, not the whole 32 s timeline (15 Nov 2026: the whole
# timeline meant 600 full-HD frames decoded, 3.5 s quiet and 7-39 s on a busy PC, over the Self-Test's budget).
FIXTURE_IN_OUT = (6000, 8000)
SELF_CHECK_EXPORT = {"width": 320, "height": 180, "quality": "Small File"}
_FIXTURE_DIRS: list[Path] = []
_STORE_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _cleanup_fixture_dirs() -> None:
    for folder in _FIXTURE_DIRS:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(_cleanup_fixture_dirs)


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _report(progress, percent: float, text: str) -> None:
    """Progress as (percent, words); a callable that takes one value gets the percent."""
    platforms._report(progress, max(0, min(100, percent)), text)


def _scaled(progress, start: float, span: float, text: str):
    """A progress(percent) for a step that fills ``span`` percent of the whole from ``start``."""
    if progress is None:
        return None

    def report(value=0, *_rest):
        try:
            value = float(value)
        except (TypeError, ValueError):
            value = 0.0
        _report(progress, start + span * max(0.0, min(100.0, value)) / 100, text)
    return report


def _stop_if_cancelled(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise InterruptedError("Cancelled.")


# ----------------------------------------------------------------------------- texts: chapters, tags, descriptions
CHAPTER_TAG = "Made by Make Chapters."   # chapters.MARKER_TAG: the comment of the markers Make Chapters writes.
CHAPTER_COLOR = "blue"                   # chapters.MARKER_COLOR: the chapter markers' colour.
UNCERTAIN_COLOR = "orange"               # quran_captions: an uncertain verse match, "Possible: ... - check".


def chapter_markers(markers) -> list[dict]:
    """The markers that become YouTube chapters, as the core decides (chapters.from_markers, question 110): the
    chapter markers (Make Chapters, blue, or "chapter" in the comment) when they make chapters, else the named
    markers that look like sections; never an uncertain verse match, a note or a range marker."""
    import chapters as core_chapters
    markers = [marker for marker in markers or [] if isinstance(marker, dict)]
    decision = core_chapters.from_markers(markers, 1 << 62)
    return [marker for marker, note in zip(markers, decision.markers) if note.used]


def transcript_chapters(project, duration_ms: int, *, start_ms: int = 0) -> list[dict]:
    """YouTube's chapters from the transcript when no marker makes them (the core's chapters.from_project: topic
    boundaries and recitations), held to the same rules; [] without that module or on any failure."""
    try:
        import chapters as core_chapters
        found = core_chapters.from_project(project)
    except Exception:  # noqa: BLE001 - a fallback: no chapters rather than a broken package
        return []
    markers = [{"position_ms": int(item.start_ms), "name": str(item.title), "color": CHAPTER_COLOR,
                "comment": CHAPTER_TAG} for item in found or []]
    return chapters_from_markers(markers, duration_ms, start_ms=start_ms)


def chapters_from_markers(markers, duration_ms: int, *, start_ms: int = 0) -> list[dict]:
    """YouTube's chapters from the markers: "0:00 Intro" first (a marker at the start names it), then each marker
    that is 10 s or more after the chapter before, the last one 10 s or more before the end; fewer than three
    chapters are no chapters (YouTube would ignore them). ``duration_ms``: the length of what is published;
    ``start_ms``: its start on the timeline (the In point when only In / Out is published: the markers before it
    are left out, the others shifted). One place decides which markers count: the core's chapters.from_markers
    (chapter markers first, else named markers that look like sections; question 110)."""
    import chapters as core_chapters
    markers = [marker for marker in markers or [] if isinstance(marker, dict)]
    return core_chapters.from_markers(markers, int(duration_ms or 0), start_ms=int(start_ms or 0)).points()


def chapters_text(chapters) -> str:
    return "\n".join(f"{checks.clock(item['at_ms'])} {item['title']}" for item in chapters or [])


def credits_block(lines) -> str:
    lines = [str(line).strip() for line in lines or [] if str(line).strip()]
    return ("Credits:\n" + "\n".join(lines)) if lines else ""


def clean_tags(tags) -> list[str]:
    """Search tags: text, trimmed, a leading # dropped, each once (any case), at most 30."""
    if isinstance(tags, str):
        tags = tags.split(",")
    cleaned, seen = [], set()
    for tag in tags or []:
        text = re.sub(r"\s+", " ", str(tag or "")).strip().lstrip("#").strip()[:100]
        if text and text.casefold() not in seen:
            seen.add(text.casefold())
            cleaned.append(text)
    return cleaned[:MAX_TAGS]


def clean_hashtags(tags) -> list[str]:
    """#Hashtags: one word each (spaces dropped), with the #, each once."""
    if isinstance(tags, str):
        tags = re.split(r"[\s,]+", tags)
    cleaned, seen = [], set()
    for tag in tags or []:
        word = re.sub(r"[^\w]", "", str(tag or ""))
        if word and word.casefold() not in seen:
            seen.add(word.casefold())
            cleaned.append(f"#{word}")
    return cleaned[:MAX_TAGS]


def final_description(package: dict) -> str:
    """The description as it is sent: the owner's text, then the chapters and the credits unless the text holds
    them already (Insert chapters / Insert credits), then the hashtags."""
    text = str(package.get("description", "") or "").strip()
    parts = [text] if text else []
    links = [str(line) for line in package.get("links", []) or [] if not str(line).strip() or str(line) not in text]
    if any(line.strip() for line in links):    # linking.py: Full Bayan, the series, the Shorts (YouTube only).
        parts.append("\n".join(links).strip("\n"))
    block = chapters_text(package.get("chapters"))
    if block and block.splitlines()[0] not in text:
        parts.append(block)
    credit_lines = [str(line) for line in package.get("credits", []) or [] if str(line).strip()]
    if credit_lines and credit_lines[0] not in text:
        parts.append(credits_block(credit_lines))
    tags = [tag for tag in package.get("hashtags", []) or [] if tag not in text]
    if tags:
        parts.append(" ".join(tags))
    return "\n\n".join(parts)


def tiktok_caption(package: dict) -> str:
    """TikTok's caption: the title, the owner's description, the credits and the hashtags (no chapters)."""
    parts = [str(package.get("title", "") or "").strip(), str(package.get("description", "") or "").strip()]
    credit_lines = [str(line) for line in package.get("credits", []) or [] if str(line).strip()]
    if credit_lines and credit_lines[0] not in parts[1]:
        parts.append(credits_block(credit_lines))
    tags = [tag for tag in package.get("hashtags", []) or [] if tag not in parts[1]]
    if tags:
        parts.append(" ".join(tags))
    return "\n\n".join(part for part in parts if part)


def parse_schedule(text, *, now: datetime | None = None) -> str:
    """"" or an ISO 8601 time with its UTC offset, at least 15 minutes ahead (a time without an offset is the PC's
    local time)."""
    text = str(text or "").strip()
    if not text:
        return ""
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise PublishError(f"The schedule '{text[:40]}' is not a date and time (for example "
                           "2026-12-01T18:00:00+05:00).") from error
    if moment.tzinfo is None:
        moment = moment.astimezone()
    now = now or datetime.now(timezone.utc)
    if moment < now + timedelta(minutes=15):
        raise PublishError("The schedule must be at least 15 minutes ahead; choose a later time, or publish now.")
    return moment.isoformat(timespec="seconds")


def target_for(width: int, height: int) -> str:
    """The export target by the sequence's shape: vertical -> Shorts / TikTok, square -> square, else 1080p (4K for
    a 4K sequence)."""
    if height > width:
        return VERTICAL
    if height == width:
        return SQUARE
    return UHD if height >= 2160 else LANDSCAPE


def flag_spellings(texts, spellings) -> list[dict]:
    """The fixture's own spelling memory (whole words, any case): one {"text", "wrong", "right"} per text and word."""
    flags = []
    for text in texts or []:
        for memory in spellings or ():
            right = str(memory.get("right", "")).strip()
            for wrong in memory.get("wrong", []) or []:
                pattern = r"(?<!\w)" + r"\s+".join(re.escape(word) for word in str(wrong).split()) + r"(?!\w)"
                for match in re.finditer(pattern, str(text), re.IGNORECASE):
                    flag = {"text": text, "wrong": match.group(0), "right": right}
                    if match.group(0) != right and flag not in flags:
                        flags.append(flag)
    return flags


# ----------------------------------------------------------------------------- a sequence's own options
# ``<data_dir>/sequence_options.json``: options kept for one sequence of a project (title, description, hashtags)
# and why. Find Shorts writes a made Short's posting note here (shorts_finder.save_posting_notes: the same file and
# format); prepare() takes them for the options left empty.
SEQUENCE_OPTIONS_FILE = "sequence_options.json"
SEQUENCE_OPTIONS_FORMAT = "cutroom-publish-sequence-options"
SEQUENCE_OPTION_FIELDS = ("title", "description", "hashtags")


def _sequence_options_data(path: Path) -> dict:
    # A damaged file is moved aside and its last good backup restored - never read as empty and saved over the
    # owner's titles (safe_json_store; architecture audit 11 P-M1).
    import safe_json_store
    return safe_json_store.read_store(
        path, lambda data: isinstance(data, dict) and data.get("format") == SEQUENCE_OPTIONS_FORMAT
        and isinstance(data.get("sequences"), dict),
        lambda: {"format": SEQUENCE_OPTIONS_FORMAT, "version": 1, "sequences": {}})


def sequence_options(folder, project_id: str, sequence: str) -> dict:
    """The options kept for one sequence: {"title", "description", "hashtags", "why"} (empty values when none)."""
    record = _sequence_options_data(Path(folder) / SEQUENCE_OPTIONS_FILE)["sequences"].get(
        f"{project_id}::{sequence}")
    record = record if isinstance(record, dict) else {}
    options = record.get("options") if isinstance(record.get("options"), dict) else {}
    return {"title": re.sub(r"\s+", " ", str(options.get("title") or "")).strip(),
            "description": str(options.get("description") or "").strip(),
            "hashtags": clean_hashtags(options.get("hashtags") or []), "why": str(record.get("why") or "")}


def set_sequence_options(folder, project_id: str, sequence: str, values: dict, *, only_empty: bool = False) -> dict:
    """Keep options for one sequence (title, description, hashtags); ``only_empty``: an option already kept is not
    changed. Returns the sequence's options now."""
    unknown = sorted(set(values or {}) - set(SEQUENCE_OPTION_FIELDS))
    if unknown:
        raise PublishError(f"Unknown sequence option(s): {', '.join(unknown)}.")
    path = Path(folder) / SEQUENCE_OPTIONS_FILE
    key = os.path.normcase(str(path))
    with _LOCKS_GUARD:
        lock = _STORE_LOCKS.setdefault(key, threading.RLock())
    with lock:
        data = _sequence_options_data(path)
        name = f"{project_id}::{sequence}"
        record = data["sequences"].get(name)
        record = record if isinstance(record, dict) else {}
        options = dict(record.get("options") or {}) if isinstance(record.get("options"), dict) else {}
        for field, value in (values or {}).items():
            value = clean_hashtags(value) if field == "hashtags" else str(value or "").strip()
            if not (only_empty and options.get(field)):
                options[field] = value
        record.update(project_id=str(project_id), sequence=str(sequence), options=options, updated=_now())
        data["sequences"][name] = record
        import safe_json_store
        try:
            safe_json_store.write_store(path, data)  # Atomic, with rolling .bak1-.bak3 copies.
        except OSError as error:
            raise PublishError(f"The options of '{sequence}' could not be saved ({error}).") from error
    return sequence_options(folder, project_id, sequence)


def default_title(project_name: str, sequence_name: str) -> str:
    for name in (project_name, sequence_name):
        name = re.sub(r"\s+", " ", str(name or "")).strip()
        if name and name.casefold() not in ("untitled", "sequence 1"):
            return name[:100]
    return "My video"


# ----------------------------------------------------------------------------- the package and its store
class Package:
    """A publish package as plain data (a dict in packages.json): the platform and channel, the export target,
    the texts, chapters and credits, privacy and schedule, the thumbnail, the rendered file, the findings, the
    state and, after an upload, the platform's video id and URL (or the folder)."""

    FIELDS = {"id": "", "platform": "folder", "channel": "", "target": "", "export": {}, "range": "all",
              "title": "", "description": "", "tags": [], "hashtags": [], "chapters": [], "credits": [],
              "privacy": "private", "schedule": "", "made_for_kids": False, "thumbnail_ms": 0, "thumbnail_path": "",
              "ai_media": "auto",
              "project": "", "sequence": "", "duration_ms": 0, "width": 0, "height": 0, "offset_ms": 0,
              "facts": {}, "transcript": "", "file": "", "exported_at": "", "export_error": "",
              "policy_checked": True, "findings": [], "checked_at": "", "upload_anyway": [], "approved": False,
              "state": "draft", "video_id": "", "url": "", "folder": "", "error": "", "notes": [],
              "upload_session": "", "sent_privacy": "", "post_at": "", "created": "", "updated": "",
              # Internal linking (linking.py): the project's id, the video's links as approved, the Studio
              # checklist after the upload.
              "project_id": "", "link": {}, "checklist": []}
    PRIVATE_FIELDS = ("facts", "transcript")      # Kept in the store; not in the list the panel shows.

    @classmethod
    def new(cls, **values) -> dict:
        record = deepcopy(cls.FIELDS)
        record.update(deepcopy(values))
        record["id"] = record["id"] or uuid.uuid4().hex[:12]
        record["created"] = record["updated"] = _now()
        return record

    @classmethod
    def public(cls, record: dict) -> dict:
        return {key: deepcopy(value) for key, value in record.items() if key not in cls.PRIVATE_FIELDS}


class PackageStore:
    """packages.json in a data folder, written atomically, one lock per file (the panel reads while a job
    writes)."""

    FORMAT = "cutroom-publish-packages"

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.path = self.folder / "packages.json"
        key = os.path.normcase(str(self.path))
        with _LOCKS_GUARD:
            self.lock = _STORE_LOCKS.setdefault(key, threading.RLock())

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not isinstance(data, dict) or data.get("format") != self.FORMAT:
            return []
        return [item for item in data.get("packages", []) if isinstance(item, dict) and item.get("id")]

    def _write(self, packages: list[dict]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".packages.{uuid.uuid4().hex[:8]}.tmp")
        try:
            temporary.write_text(json.dumps({"format": self.FORMAT, "version": 1, "packages": packages}, indent=1,
                                            ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            raise PublishError(f"The publish queue could not be saved ({error}); check the free disk space.") \
                from error
        finally:
            temporary.unlink(missing_ok=True)

    def all(self) -> list[dict]:
        with self.lock:
            return self._read()

    def get(self, package_id: str) -> dict:
        with self.lock:
            for item in self._read():
                if item.get("id") == package_id:
                    return {**deepcopy(Package.FIELDS), **item}
        raise PublishError("That package is no longer in the publish queue; prepare it again.")

    def add(self, record: dict) -> dict:
        with self.lock:
            packages = self._read()
            packages.append(record)
            self._write(packages)
        return deepcopy(record)

    def update(self, package_id: str, **changes) -> dict:
        with self.lock:
            packages = self._read()
            for item in packages:
                if item.get("id") == package_id:
                    item.update(deepcopy(changes))
                    item["updated"] = _now()
                    self._write(packages)
                    return {**deepcopy(Package.FIELDS), **item}
        raise PublishError("That package is no longer in the publish queue; prepare it again.")

    def remove(self, package_id: str) -> dict | None:
        with self.lock:
            packages = self._read()
            kept = [item for item in packages if item.get("id") != package_id]
            gone = next((item for item in packages if item.get("id") == package_id), None)
            if gone is not None:
                self._write(kept)
            return gone


# ----------------------------------------------------------------------------- the project: the host's or a fixture's
def _snapshot_sequence(project) -> dict:
    duration = int(project.duration_ms)
    try:
        fps = float(project.frame_rate)
    except (TypeError, ValueError, AttributeError):
        fps = 30.0
    return {"name": getattr(project, "sequence_name", "") or project.name, "width": int(project.width),
            "height": int(project.height), "fps": fps, "duration_ms": duration,
            "in_ms": int(project.timeline_in_ms or 0), "out_ms": int(project.timeline_out_ms or duration)}


def _snapshot_markers(project) -> list[dict]:
    return [{"position_ms": int(marker.position_ms), "name": str(marker.name),
             "color": str(getattr(marker, "color", "purple")), "duration_ms": int(getattr(marker, "duration_ms", 0)),
             "comment": str(getattr(marker, "comment", ""))}
            for marker in sorted(project.markers, key=lambda item: item.position_ms)]


def _snapshot_captions(project) -> list[dict]:
    from subtitles import caption_track_cues
    return [{"start_ms": int(start), "end_ms": int(end), "text": text} for start, end, text in
            caption_track_cues(project)]


def _snapshot_caption_tracks(project) -> list[dict]:
    """Each caption track on its own (subtitles.sidecar_track_choice: a translation is never mixed with the
    original), the original first: [{"name", "language" (a translation's code, "" for the original),
    "translation", "cues": [{"start_ms", "end_ms", "text"}]}]. [] on a core without per-track captions."""
    try:
        from caption_translate import LANGUAGES as TRANSLATED, track_name
        from subtitles import sidecar_track_choice
    except ImportError:
        return []
    by_track, first = sidecar_track_choice(project)
    codes = {track_name(code): code for code in TRANSLATED}
    names = sorted(by_track, key=lambda name: name != first)   # The original first, the others in track order.
    return [{"name": name, "language": codes.get(name, ""), "translation": name in codes,
             "cues": [{"start_ms": int(start), "end_ms": int(end), "text": text} for start, end, text in
                      by_track[name]]} for name in names]


def core_data_dir(view) -> Path | None:
    """Cutroom's own data folder (where the sound credits are remembered): the view's ``core_data_dir`` when it has
    one, else the folder above <data>/extensions-data/<id> (this extension's data folder); None when unknown."""
    folder = getattr(view, "core_data_dir", None)
    if folder:
        return Path(folder)
    try:
        data = Path(view.data_dir)
    except (TypeError, ValueError, AttributeError):
        return None
    return data.parent.parent if data.parent.name == "extensions-data" else None


class HostView:
    """The open project, through the api's v2.2 calls (with the snapshot as the answer on an older core)."""

    fixture = False

    def __init__(self, api):
        self.api = api

    @property
    def data_dir(self) -> Path:
        return Path(self.api.data_dir)

    def _call(self, name: str, *args, **kwargs):
        function = getattr(self.api, name, None)
        if function is None:
            return None
        try:
            return function(*args, **kwargs)
        except ValueError as error:
            raise PublishError(str(error)) from error

    def project(self):
        try:
            return self.api.project_snapshot()
        except ValueError as error:
            raise PublishError(f"The open project could not be read ({error}).") from error

    def sequence(self, project=None) -> dict:
        found = self._call("sequence")
        return dict(found) if isinstance(found, dict) else _snapshot_sequence(project or self.project())

    def markers(self, project=None) -> list[dict]:
        found = self._call("markers")
        return list(found) if isinstance(found, list) else _snapshot_markers(project or self.project())

    def captions(self, project=None) -> list[dict]:
        found = self._call("caption_texts")
        return list(found) if isinstance(found, list) else _snapshot_captions(project or self.project())

    def spelling_flags(self, texts) -> list[dict]:
        found = self._call("spelling_flags", list(texts))
        return list(found) if isinstance(found, list) else []

    def transcript(self, max_chars: int = TRANSCRIPT_CHARS) -> str:
        found = self._call("transcript", max_chars)
        return str(found or "")

    def playhead(self) -> int:
        try:
            return int(getattr(self.api, "playhead_ms", 0) or 0)
        except (TypeError, ValueError):
            return 0

    def brand_kit(self):
        try:
            return self.api.brand_kit()
        except (ValueError, AttributeError):
            return None

    def asset_command(self, command_id: str, args: dict):
        """A read-only Asset Hub command on a copy of the open project (api.dry_run: nothing changes); None when
        the Asset Hub is not installed or the command failed."""
        dry_run = getattr(self.api, "dry_run", None)
        if dry_run is None:
            return None
        try:
            answer = dry_run(command_id, dict(args))
        except ValueError:
            return None
        return answer.get("result") if isinstance(answer, dict) and answer.get("ok") else None

    def export(self, settings: dict, out_path: Path, progress=None, cancel=None) -> Path:
        export = getattr(self.api, "export", None)
        if export is None:
            raise PublishError("This Cutroom cannot export for extensions (api.export is missing); update Cutroom "
                               "Local.")
        return Path(export(dict(settings), out_path, progress=progress, cancel=cancel))

    def frame(self, at_ms: int, out_png, height: int = 720) -> Path:
        frame = getattr(self.api, "frame", None)
        if frame is not None:
            return Path(frame(int(at_ms), out_png, height=height))
        return Path(self.api.render.frame(self.project().to_dict(), int(at_ms), out_png, height=height))

    def loudness(self, path) -> dict:
        analyze = getattr(self.api, "analyze_loudness", None)
        if analyze is None:
            from media_engine import analyze_loudness as analyze
        return analyze(path)

    def export_audits(self, project_id: str) -> list[dict]:
        """The export audit's records of this video, newest first, each with its "override" when the owner kept a
        failing export anyway (decision R21; api.export_audits, Extension API v2.5); [] on an older core."""
        found = self._call("export_audits", project_id)
        return [dict(item) for item in found if isinstance(item, dict)] if isinstance(found, list) else []


_GUI = []


def _ensure_gui():
    """Rendering text graphics needs a QGuiApplication; the app has one, a test or the command line may not."""
    from PySide6.QtGui import QGuiApplication
    application = QGuiApplication.instance()
    if application is None:
        from PySide6.QtWidgets import QApplication
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        application = QApplication([])
        _GUI.append(application)
    return application


class FixtureView(HostView):
    """A fixture editor's own project (the command examples, the install check): read directly, its media made
    real with the Self-Test's stand-ins, its own data folder and spelling memory, a small export."""

    fixture = True

    def __init__(self, editor, api=None):
        super().__init__(api)
        self.editor = editor
        self._real = None

    @property
    def data_dir(self) -> Path:
        return Path(self.editor.publishing_data)

    def real(self):
        """A copy of the fixture's project whose placeholder media are real files (the Self-Test's realize)."""
        if self._real is None:
            from self_test import realize
            self._real = realize(self.editor.project)
        return self._real

    def project(self):
        return self.real()

    def sequence(self, project=None) -> dict:
        return _snapshot_sequence(project or self.editor.project)

    def markers(self, project=None) -> list[dict]:
        return _snapshot_markers(project or self.editor.project)

    def captions(self, project=None) -> list[dict]:
        return _snapshot_captions(project or self.editor.project)

    def spelling_flags(self, texts) -> list[dict]:
        return flag_spellings(texts, getattr(self.editor, "publishing_spellings", ()))

    def transcript(self, max_chars: int = TRANSCRIPT_CHARS) -> str:
        from auto_plan import timeline_transcript
        return timeline_transcript(self.editor.project, max_chars=max_chars)[0]

    def playhead(self) -> int:
        return int(getattr(self.editor, "playhead_ms", 0) or 0)

    def brand_kit(self):
        return None

    def asset_command(self, command_id: str, args: dict):
        import command_layer
        try:
            answer = command_layer.dry_run(self.editor, command_id, dict(args))
        except ValueError:
            return None
        return answer.get("result") if answer.get("ok") else None

    def export(self, settings: dict, out_path: Path, progress=None, cancel=None) -> Path:
        from media_engine import RenderCancelled, render_project
        real = deepcopy(self.real())
        values = {**settings, **dict(getattr(self.editor, "publishing_export", {}) or {})}
        if values.get("fps"):
            real.fps = int(values["fps"])
        size = TARGETS.get(values.get("target", "")) or (None, None)
        width, height = values.get("width") or size[0], values.get("height") or size[1]
        frame_window = None
        if values.get("range") == "in-out":
            # As the host's export does: Timeline In to Out only, its frames counted at the output rate.
            from media_engine import MediaError
            from render_ranges import FrameRange
            try:
                window = FrameRange.from_ms(real, real.timeline_in_ms, real.timeline_out_ms or real.duration_ms)
            except MediaError as error:
                raise ValueError(str(error)) from error
            frame_window = (window.first, window.stop)
        _ensure_gui()
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            return Path(render_project(real, out_path, fast=bool(values.get("fast", True)), width=width, height=height,
                                       quality=values.get("quality", "High"), overwrite=True, cancel_event=cancel,
                                       progress=progress, frame_window=frame_window))
        except RenderCancelled as error:
            raise InterruptedError("Cancelled.") from error

    def frame(self, at_ms: int, out_png, height: int = 720) -> Path:
        from media_engine import render_frame
        _ensure_gui()
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        return Path(render_frame(self.real(), int(at_ms), out_png, height=height, overwrite=True))

    def loudness(self, path) -> dict:
        from media_engine import analyze_loudness
        return analyze_loudness(path)

    def export_audits(self, project_id: str) -> list[dict]:
        return [dict(item) for item in getattr(self.editor, "publishing_audits", []) or []]


# ----------------------------------------------------------------------------- the publisher
def _param(name, kind, required=False, description="", default=None, choices=None) -> dict:
    spec = {"name": name, "type": kind, "required": required, "description": description}
    if not required:
        spec["default"] = default
    if choices:
        spec["choices"] = list(choices)
    return spec


class Publisher:
    """The extension's work on the api object: the panel calls this (``pub``), the command layer calls its
    handlers. ``transport`` and ``platform_options`` ({platform id: keyword arguments: endpoints, chunk sizes, a
    clock}) are for tests."""

    PublishError = PublishError

    def __init__(self, api, transport=None, *, platform_options: dict | None = None):
        self.api = api
        self.transport = transport or platforms.Transport(USER_AGENT)
        self.platform_options = dict(platform_options or {})
        self._provider = None
        self._provider_id = ""
        self._releases = None

    @property
    def linking(self):
        """The links between the owner's own videos: Shorts and their long video, series, languages, caption
        tracks (linking.py)."""
        if getattr(self, "_linking", None) is None:
            self._linking = _load_sibling("linking").Linker(self)
        return self._linking

    def _log(self, text: str) -> None:
        log = getattr(self.api, "log", None)
        if log is not None:
            log.warning("%s", text)

    def _link_snapshot(self, view: HostView, project, sequence: dict) -> dict:
        """The video's links for a package; {} when they cannot be read (linking never stops a package)."""
        try:
            return self.linking.snapshot(view, project, str(getattr(project, "id", "") or ""),
                                         str(sequence.get("name", "") or ""))
        except Exception as error:  # noqa: BLE001 - linking is an extra
            self._log(f"The links of this video could not be read: {error}")
            return {}

    @property
    def releases(self):
        """One video to several platforms with one final approval, and the publish queue (release.py)."""
        if self._releases is None:
            self._releases = _load_sibling("release").Releases(self)
        return self._releases

    # -- views, store, platforms ----------------------------------------------------------------
    def view(self, editor=None) -> HostView:
        if editor is not None and getattr(editor, "publishing_data", None) is not None:
            return FixtureView(editor, self.api)
        return HostView(self.api)

    def store(self, editor=None) -> PackageStore:
        return PackageStore(self.view(editor).data_dir)

    def platform(self, ident: str, view: HostView | None = None):
        if ident not in PLATFORM_IDS:
            raise PublishError(f"The platform is youtube, tiktok, instagram, facebook or folder, not '{ident}'.")
        root = (view or self.view()).data_dir / "packages"
        if ident == "folder":
            return platforms.Folder(self.api, root=root)
        options = dict(self.platform_options.get(ident, {}))
        if getattr(platforms.PLATFORMS[ident], "manual", False):
            options.setdefault("root", root)   # The manual export goes where the folder packages go.
        return platforms.PLATFORMS[ident](self.api, self.transport, **options)

    def approved(self, ident: str) -> bool:
        """Whether the owner said the platform approved the app (TikTok's audit; YouTube's verification, no longer
        needed for public uploads since 2 Nov 2026); until then a platform that reviews apps uploads privately
        (question 30)."""
        return bool((self.api.settings.get("approved", {}) or {}).get(ident, False))

    def private_only(self, ident: str, platform=None) -> bool:
        """Whether every upload to the platform is forced private now: only a platform that still locks an unreviewed
        app to private (TikTok; not YouTube since 2 Nov 2026, platforms.YOUTUBE_RULES) and only until the owner ticks
        that its app was approved."""
        platform = platform if platform is not None else self.platform(ident)
        return bool(getattr(platform, "private_until_approved", True)) and not self.approved(ident)

    def set_approved(self, ident: str, approved: bool) -> None:
        if ident not in ("youtube", "tiktok"):
            raise PublishError("Only YouTube and TikTok review apps; the folder needs no approval.")
        values = dict(self.api.settings.get("approved", {}) or {})
        values[ident] = bool(approved)
        self.api.settings.set("approved", values)

    def platforms(self) -> list[dict]:
        """The platforms for the panel's Accounts and the platform list (quick: no network)."""
        hints = {"youtube": "Upload to your YouTube channels: private, unlisted or public as you choose for each video "
                            "(private by default).",
                 "tiktok": "Post to your TikTok account (private until the app audit passes).",
                 "instagram": "Instagram Reels: waiting for your Meta accounts; meanwhile the 9:16 video and its "
                              "caption are written for you to post by hand.",
                 "facebook": "Your Facebook Page: waiting for your Meta accounts; meanwhile the video and its "
                             "caption are written for you to post by hand.",
                 "folder": platforms.Folder.LIMIT_WORDS["summary"]}
        listed = []
        for ident in PLATFORM_IDS:
            platform = self.platform(ident)
            record = platform.describe(private_only=self.private_only(ident, platform))
            record["description"] = hints[ident]
            listed.append(record)
        return listed

    def set_client(self, platform_id: str, client_id: str, client_secret: str = "") -> None:
        """The owner's own app registration for a platform (question 29), kept with api.secrets."""
        platform = self.platform(platform_id)
        if not platform.needs_sign_in and not getattr(platform, "manual", False):
            raise PublishError("The folder needs no app keys.")
        platform.set_client(client_id, client_secret)

    def sign_in(self, platform_id: str, cancel=None) -> dict:
        """The platform's sign-in in the browser (slow: run it in a job); the first account signed in."""
        platform = self.platform(platform_id)
        if not platform.needs_sign_in:
            raise PublishError("The folder needs no sign-in.")
        return platform.sign_in(cancel)

    def sign_out(self, platform_id: str, account_id: str) -> None:
        self.platform(platform_id).sign_out(account_id)

    def targets(self) -> list[str]:
        """The export targets (export_dialog.EXPORT_TARGETS' names)."""
        try:
            from export_dialog import EXPORT_TARGETS
            return [name for name in EXPORT_TARGETS]
        except ImportError:
            return list(TARGETS)

    # -- the package ------------------------------------------------------------------------------
    def _options(self, options) -> dict:
        options = dict(options or {})
        unknown = sorted(set(options) - set(OPTIONS))
        if unknown:
            raise PublishError(f"Unknown package option(s): {', '.join(unknown)}.")
        return options

    def _facts(self, view: HostView, package: dict) -> dict:
        """What the checks need, read from the project now (the UI thread): the project's facts, the captions,
        the spelling flags of the captions, the title and the description, the library sounds' licences."""
        project = view.project()
        facts = checks.facts_of(project)
        facts["captions"] = view.captions(project)
        # One caption track an upload (linking.caption_tracks): the original, a translation only when ticked.
        facts["caption_tracks"] = _snapshot_caption_tracks(project)
        texts = [item["text"] for item in facts["captions"] if str(item.get("text", "")).strip()]
        texts += [text for text in (package.get("title", ""), package.get("description", "")) if text.strip()]
        facts["spelling"] = view.spelling_flags(texts) if texts else []
        sounds = [source for source in facts["sources"]
                  if source["media_type"] == "Audio" and checks.library_id(source["path"])]
        facts["library_audio"] = self._library_audio(view) if sounds else {}
        library = [source for source in facts["sources"] if checks.library_file(source["path"])]
        facts["library_generated"] = self._library_generated(view) if library else {}
        facts["nasheeds"] = self._nasheed_origins(facts["sources"])
        facts["sound_credits"] = self.sound_records(view, facts["sources"])  # checks.music_credits
        return facts

    @staticmethod
    def _library_generated(view: HostView) -> dict | None:
        """The asset library's pictures, videos and sounds a model made (the Asset Hub's licence "Generated"), as
        {library id: {"title", "licence"}}; None when the Asset Hub cannot be asked."""
        found = view.asset_command("asset.search", {"query": "generated", "kinds": ["photo", "video", "audio"],
                                                    "sources": ["library"], "limit": 200})
        if found is None:
            return None
        return {str(item.get("id")): {"title": str(item.get("title", "")), "licence": str(item.get("licence", ""))}
                for item in found if isinstance(item, dict)
                and str(item.get("licence", "")) == checks.GENERATED_LICENCE}

    @staticmethod
    def _nasheed_origins(sources) -> dict:
        """{source id: origin} of the timeline's sounds that the owner's nasheed library knows ("owner": from his own
        folder; anything else came from an approved source) - read from the core's library when the app set it
        (project.Editor.nasheed_library), {} otherwise."""
        try:
            from project import Editor
        except ImportError:
            return {}
        library = getattr(Editor, "nasheed_library", None)
        if library is None:
            return {}
        found = {}
        for source in sources:
            if source.get("media_type") not in ("Audio", "Video") or not source.get("path"):
                continue
            try:
                track = library.find(source["path"])
            except (OSError, ValueError):
                continue
            if track is not None and not track.get("missing"):
                found[str(source["id"])] = str(track.get("origin") or "")
        return found

    @staticmethod
    def _library_audio(view: HostView) -> dict | None:
        found = view.asset_command("asset.search", {"query": "audio", "kinds": ["audio"], "sources": ["library"],
                                                    "limit": 200})
        if found is None:
            return None
        return {str(item.get("id")): {"licence": str(item.get("licence", "")), "title": str(item.get("title", "")),
                                      "use": str(item.get("use", ""))} for item in found if isinstance(item, dict)}

    def credits_lines(self, editor=None, view: HostView | None = None) -> list[str]:
        """The credit lines the Asset Hub says the project's assets require ([] without the Asset Hub), then the
        credits of the sound files the timeline uses, word for word as the owner pasted them at import
        (asset_library.credit_lines; OWNER_REQUESTS 94)."""
        view = view or self.view(editor)
        found = view.asset_command("asset.credits", {"format": "text"})
        lines = [str(line) for line in found or [] if str(line).strip()]
        records = self.sound_records(view)
        if records:
            import asset_library
            lines += [line for line in asset_library.credit_lines(records.values()) if line not in lines]
        lines += [line for line in self.motion_credit_lines(view) if line not in lines]
        return lines

    @staticmethod
    def motion_credit_lines(view: HostView) -> list[str]:
        """The credits of the motion assets the video uses - its media files and the files its motion overlays draw
        (motion_overlay.credit_lines, from the motion asset cache in Cutroom's data folder); [] when that folder is
        not known (a fixture's own data folder) or the core has no motion library."""
        folder = core_data_dir(view)
        if folder is None:
            return []
        try:
            import motion_overlay
        except ImportError:
            return []
        try:
            project = view.project()
        except PublishError:
            return []
        try:
            return [str(line) for line in motion_overlay.credit_lines(project, folder) if str(line).strip()]
        except (OSError, ValueError):
            return []

    @staticmethod
    def sound_records(view: HostView, sources=None) -> dict | None:
        """{source id: where the sound file is from (asset_library.SoundCredits, by its SHA-256) or None} for the
        timeline's sound files (``sources``: facts_of's, else read from the project); None when the core's register
        cannot be found here (an older Cutroom, a fixture's own data folder)."""
        folder = core_data_dir(view)
        if folder is None:
            return None
        try:
            import asset_library
        except ImportError:
            return None
        if sources is None:
            project = view.project()
            used = {clip.source_id for clip in project.clips if not getattr(clip, "is_group", False)}
            sources = [{"id": source.id, "media_type": source.media_type, "path": str(source.path or "")}
                       for source in project.sources if source.id in used]
        register = asset_library.SoundCredits(folder)
        return {str(source["id"]): register.for_file(source["path"]) for source in sources
                if source.get("media_type") == "Audio" and source.get("path")}

    def _sequence_options(self, view: HostView, project, sequence: dict) -> dict:
        """The options kept for the open sequence (sequence_options); empty ones when they cannot be read."""
        try:
            return sequence_options(view.data_dir, str(getattr(project, "id", "") or ""),
                                    str(sequence.get("name", "") or ""))
        except (OSError, TypeError, ValueError) as error:
            self._log(f"The options kept for this sequence could not be read: {error}")
            return {"title": "", "description": "", "hashtags": [], "why": ""}

    def _hashtags(self, view: HostView, platform: str, width: int, height: int, duration_ms: int, given,
                  kept=()) -> list:
        """The options' hashtags; without them the Brand Kit's, then the ones kept for the sequence (``kept``: a
        Short's posting note); #Shorts first for a vertical YouTube video of 3 minutes or less."""
        tags = clean_hashtags(given) if given else []
        kit = view.brand_kit()
        if not given and isinstance(kit, dict):
            tags = clean_hashtags(kit.get("hashtags") or kit.get("tags") or [])
        if not given and kept:
            tags = clean_hashtags(list(tags) + list(kept))
        shorts = platforms.YouTube.LIMITS["shorts_ms"]
        if platform == "youtube" and width and height and height >= width and duration_ms <= shorts:
            if "#shorts" not in {tag.casefold() for tag in tags}:
                tags.insert(0, "#Shorts")
        return tags

    def prepare(self, platform: str, options: dict | None = None, editor=None) -> dict:
        """A new package (state draft) from the options and the project's defaults; the project is read now, on
        the calling thread (the UI thread for the panel). Options: title, description, tags, hashtags, privacy,
        schedule, target, thumbnail_ms, thumbnail_path, channel, made_for_kids, range ("all" / "in-out")."""
        options = self._options(options)
        platform = str(platform or "").strip().lower()
        target_platform = self.platform(platform)
        view = self.view(editor)
        project = view.project()
        sequence = view.sequence(project)
        privacy = str(options.get("privacy") or "private")
        if privacy not in PRIVACY:
            raise PublishError(f"The privacy is private, unlisted or public, not '{privacy}'.")
        ai_media = _ai_media(options.get("ai_media"))
        schedule = parse_schedule(options.get("schedule", ""))
        if schedule and platform == "tiktok":
            raise PublishError("TikTok's API posts at once: leave the schedule empty, or schedule the post in TikTok "
                               "from the folder package.")
        span = str(options.get("range") or "all")
        if span not in RANGES:
            raise PublishError("The range is all (the whole sequence) or in-out (the In / Out window).")
        start = int(sequence.get("in_ms", 0) or 0) if span == "in-out" else 0
        end = int(sequence.get("out_ms", 0) or sequence.get("duration_ms", 0) or 0) if span == "in-out" else \
            int(sequence.get("duration_ms", 0) or 0)
        duration = max(0, end - start)
        if duration <= 0:
            raise PublishError("The sequence is empty: put something on the timeline before you publish it.")
        width, height = int(sequence.get("width", 0) or 0), int(sequence.get("height", 0) or 0)
        own_target = target_platform.target_for(width, height) if hasattr(target_platform, "target_for") else ""
        target = str(options.get("target") or "").strip() or own_target or target_for(width, height)
        if target not in self.targets() and target not in TARGETS:
            raise PublishError(f"'{target}' is not an export target; choose one of: {', '.join(self.targets())}.")
        extra = {key: value for key, value in dict(options.get("export") or {}).items() if key in EXPORT_KEYS}
        size = TARGETS.get(target)
        if extra.get("width") and extra.get("height"):
            size = (int(extra["width"]), int(extra["height"]))
        export_width, export_height = size if size else (width, height)
        # The sequence's own options (a Short's posting note from Find Shorts) fill what the options leave empty.
        kept = self._sequence_options(view, project, sequence)
        title = re.sub(r"\s+", " ", str(options.get("title") or "")).strip()[:MAX_TITLE] or \
            kept["title"][:MAX_TITLE] or default_title(getattr(project, "name", ""), sequence.get("name", ""))
        description = (str(options.get("description") or "").strip() or kept["description"])[:MAX_DESCRIPTION]
        channel = str(options.get("channel") or "")
        if target_platform.needs_sign_in:
            accounts = target_platform.accounts()
            if channel and accounts and channel not in {item["id"] for item in accounts}:
                raise PublishError(f"The {target_platform.title} account '{channel}' is not signed in; choose "
                                   "another.")
            channel = channel or (accounts[0]["id"] if accounts else "")
        thumbnail_path = str(options.get("thumbnail_path") or "").strip()
        if thumbnail_path and Path(thumbnail_path).suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
            raise PublishError("A thumbnail is a PNG, JPEG or WebP picture.")
        if thumbnail_path and not Path(thumbnail_path).is_file():
            raise PublishError(f"The thumbnail picture {thumbnail_path} is missing.")
        thumbnail_ms = options.get("thumbnail_ms")
        if thumbnail_ms is None:
            thumbnail_ms = view.playhead() - start
        thumbnail_ms = max(0, min(int(thumbnail_ms), max(0, duration - 1)))
        package = Package.new(
            platform=platform, channel=channel, target=target, export=extra, range=span, title=title,
            description=description, tags=clean_tags(options.get("tags", [])),
            hashtags=self._hashtags(view, platform, export_width, export_height, duration,
                                    options.get("hashtags"), kept["hashtags"]),
            chapters=self._chapters(view, project, duration, start)[:100],
            credits=self.credits_lines(view=view), privacy=privacy, schedule=schedule,
            made_for_kids=bool(options.get("made_for_kids", False)), ai_media=ai_media, thumbnail_ms=thumbnail_ms,
            thumbnail_path=thumbnail_path, project=str(getattr(project, "name", "")),
            sequence=str(sequence.get("name", "")), duration_ms=duration, width=int(export_width or 0),
            height=int(export_height or 0), offset_ms=start, transcript=view.transcript(TRANSCRIPT_CHARS),
            policy_checked=not view.fixture, project_id=str(getattr(project, "id", "") or ""),
            link=self._link_snapshot(view, project, sequence))
        package["facts"] = self._facts(view, package)
        return Package.public(self.store(editor).add(package))

    def refresh(self, package_id: str, editor=None) -> dict:
        """The package's project facts, captions, spelling flags, chapters, credits and transcript read again
        (the UI thread), for a package re-used after the project changed."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        package = store.get(package_id)
        project = view.project()
        sequence = view.sequence(project)
        start = int(package.get("offset_ms", 0) or 0)
        end = start + int(package.get("duration_ms", 0) or 0)
        if package.get("range") != "in-out":
            end = int(sequence.get("duration_ms", 0) or 0)
        changes = {"facts": self._facts(view, package), "transcript": view.transcript(TRANSCRIPT_CHARS),
                   "chapters": self._chapters(view, project, max(0, end - start), start)[:100],
                   "credits": self.credits_lines(view=view), "duration_ms": max(0, end - start)}
        if package.get("link"):
            changes["link"] = self._link_snapshot(view, project, sequence) or package["link"]
        return Package.public(store.update(package_id, **changes))

    def update(self, package_id: str, options: dict, editor=None) -> dict:
        """Change a package's texts and choices (a draft, checked or failed one); the facts are read again."""
        options = self._options(options)
        store = self.store(editor)
        package = store.get(package_id)
        if package["state"] in ("uploading", "uploaded"):
            raise PublishError("An uploading or uploaded package cannot change; prepare a new one.")
        changes = {}
        for key in ("title", "description"):
            if key in options:
                changes[key] = str(options[key] or "").strip()
        if "tags" in options:
            changes["tags"] = clean_tags(options["tags"])
        if "hashtags" in options:
            changes["hashtags"] = clean_hashtags(options["hashtags"])
        if "privacy" in options:
            if options["privacy"] not in PRIVACY:
                raise PublishError(f"The privacy is private, unlisted or public, not '{options['privacy']}'.")
            changes["privacy"] = options["privacy"]
        if "schedule" in options:
            changes["schedule"] = parse_schedule(options["schedule"])
        if "thumbnail_ms" in options and options["thumbnail_ms"] is not None:
            changes["thumbnail_ms"] = max(0, int(options["thumbnail_ms"]))
        if "thumbnail_path" in options:
            changes["thumbnail_path"] = str(options["thumbnail_path"] or "")
        if "made_for_kids" in options:
            changes["made_for_kids"] = bool(options["made_for_kids"])
        if "ai_media" in options:
            changes["ai_media"] = _ai_media(options["ai_media"])
        store.update(package_id, **changes, state="draft" if package["state"] == "checked" else package["state"])
        return self.refresh(package_id, editor)

    def get(self, package_id: str, editor=None) -> dict:
        return Package.public(self.store(editor).get(package_id))

    def packages(self, editor=None) -> list[dict]:
        """Every package of the queue with its state, the newest first (quick: the stored list)."""
        listed = [Package.public({**Package.FIELDS, **item}) for item in self.store(editor).all()]
        return sorted(listed, key=lambda item: item.get("created", ""), reverse=True)

    list = packages

    def remove(self, package_id: str, editor=None) -> None:
        """Take a package out of the queue with its rendered file and thumbnail (a written package folder stays);
        not while it uploads."""
        store = self.store(editor)
        package = store.get(package_id)
        if package["state"] == "uploading":
            raise PublishError("The package is uploading; cancel the upload first.")
        store.remove(package_id)
        folder = store.folder
        thumbnails = sorted((folder / "thumbnails").glob(f"{package_id}.*"))
        for kind in ("thumbnails", "exports"):   # The composer's variants A / B / C (thumbnail_composer).
            thumbnails += sorted((folder / kind).glob(f"{package_id}-thumbnail-*.*"))
        shutil.rmtree(folder / "thumbnails" / f"{package_id}-work", ignore_errors=True)
        for path in (folder / "exports" / f"{package_id}.mp4", *thumbnails):
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass

    # -- texts for the panel ------------------------------------------------------------------------
    def chapters_text(self, editor=None) -> str:
        """The chapters of the markers as YouTube writes them ("0:00 Intro" lines), "" when they make none."""
        view = self.view(editor)
        project = view.project() if view.fixture else None
        sequence = view.sequence(project)
        return chapters_text(self._chapters(view, project, int(sequence.get("duration_ms", 0) or 0), 0))

    def chapters_note(self, editor=None) -> str:
        """Where the chapters come from and which markers were used or skipped and why, in plain words (the core's
        chapters.decide; question 110); "" when that cannot be read."""
        view = self.view(editor)
        try:
            import chapters as core_chapters
            project = view.project()
            sequence = view.sequence(project)
            return core_chapters.decide(project, markers=view.markers(project),
                                        duration_ms=int(sequence.get("duration_ms", 0) or 0)).summary()
        except Exception:  # noqa: BLE001 - a note only: the chapters themselves are not changed by a failure
            return ""

    @staticmethod
    def _chapters(view: HostView, project, duration_ms: int, start_ms: int = 0) -> list[dict]:
        """The chapters of what is published: from the chapter markers (chapter_markers: never an uncertain verse
        match or a note), else from the transcript (the core's chapters.from_project)."""
        found = chapters_from_markers(view.markers(project), duration_ms, start_ms=start_ms)
        if found:
            return found
        try:
            snapshot = project if project is not None else view.project()
        except PublishError:
            return []
        return transcript_chapters(snapshot, duration_ms, start_ms=start_ms)

    def credits_text(self, editor=None) -> str:
        """The credit lines the project's assets require, under "Credits:", "" when none."""
        return credits_block(self.credits_lines(editor))

    def suggested_frames(self, editor=None) -> list[int]:
        """Three frames for the thumbnail: the three best of Cutroom's thumbnail scores (sharp, well exposed, a face
        of a good size; Extension API v2.3) when the host has them, else three seconds into each of the first three
        chapters, else a quarter, the half and three quarters of the sequence."""
        view = self.view(editor)
        if not view.fixture and callable(getattr(self.api, "thumbnail_scores", None)):
            try:
                scored = self.api.thumbnail_scores(6) or []
            except (ValueError, OSError):
                scored = []
            best = [int(item["ms"]) for item in sorted(scored, key=lambda item: -float(item.get("score", 0)))
                    if isinstance(item, dict) and "ms" in item][:3]
            if len(best) == 3:
                return best
        project = view.project() if view.fixture else None
        sequence = view.sequence(project)
        duration = int(sequence.get("duration_ms", 0) or 0)
        if duration <= 0:
            return []
        chapters = chapters_from_markers(view.markers(project), duration)
        if len(chapters) >= 3:
            return [min(duration - 1, item["at_ms"] + 3000) for item in chapters[:3]]
        return [duration // 4, duration // 2, duration * 3 // 4]

    def frame(self, ms: int, out_png, height: int = 360, editor=None) -> Path:
        """One frame of the project as a picture (the thumbnail picker)."""
        try:
            return self.view(editor).frame(int(ms), out_png, height=height)
        except ValueError as error:
            raise PublishError(f"The frame at {checks.clock(ms)} could not be made ({error}).") from error

    # -- the thumbnail composer (Phase E rank 21: three variants for YouTube Studio's Test & Compare) ------------
    # The core's thumbnail_composer makes the pictures; tests set these to stand-ins (no model on this PC is used).
    thumbnail_detector_factory = None    # factory(model, (w, h)) -> detect(frame); None: YuNet when installed.
    thumbnail_segmenter_factory = None   # factory(model, (w, h)) -> mask(frame); None: the person model if any.
    thumbnail_person_model = None        # The person model file; None: this PC's (subject_isolation).
    THUMBNAIL_CANDIDATES = 6             # Frames rated for the three variants.

    def thumbnail_plan(self, package_id: str, title: str | None = None, *, no_faces: bool = False,
                       editor=None) -> dict:
        """What ``make_thumbnails`` needs, read on the UI thread: the package's shape (1280 x 720, or 1080 x 1920
        for a vertical video / Short), the short title (the package's title, at most five words, unless given),
        the Brand Kit, the face model, the folder beside the export, and the timeline spans that show a picture the
        Asset Hub records as generated - those frames are never used (the Islamic rule: the owner's own frames
        only, no generated people)."""
        composer = _thumbnail_composer()
        view = self.view(editor)
        package = PackageStore(view.data_dir).get(package_id)
        width, height = int(package.get("width") or 0), int(package.get("height") or 0)
        shape = "vertical" if height > width else "landscape"
        text = composer.short_title(package.get("title", "")) if title is None else str(title).strip()
        try:
            project = view.project()
        except PublishError:
            project = None
        records = (package.get("facts") or {}).get("library_generated") or {}
        file = str(package.get("file") or "")
        folder = Path(file).parent if file and Path(file).is_file() else view.data_dir / "thumbnails"
        face_model = ""
        if not view.fixture:
            try:
                import tracking
                found = tracking.face_model_available(Path(view.data_dir).parent.parent)
                face_model = str(found) if found else ""
            except (ImportError, OSError):
                face_model = ""
        return {"package_id": package_id, "shape": shape, "title": text, "no_faces": bool(no_faces),
                "kit": view.brand_kit(), "generated": generated_spans(project, records), "folder": str(folder),
                "work": str(view.data_dir / "thumbnails" / f"{package_id}-work"), "face_model": face_model,
                "offset_ms": int(package.get("offset_ms", 0) or 0),
                "duration_ms": int(package.get("duration_ms", 0) or 0)}

    def thumbnail_times(self, plan: dict, editor=None) -> list[int]:
        """Timeline times of the candidate frames: Cutroom's thumbnail scores (best first) when the host has them,
        else times spread over the published part; never a time inside a generated picture's span."""
        view = self.view(editor)
        count = self.THUMBNAIL_CANDIDATES
        start, duration = int(plan["offset_ms"]), max(1, int(plan["duration_ms"]))
        spans = [tuple(span) for span in plan.get("generated") or []]

        def usable(ms: int) -> bool:
            return start <= ms < start + duration and not any(low <= ms < high for low, high in spans)
        scored = []
        if not view.fixture and callable(getattr(self.api, "thumbnail_scores", None)):
            try:
                scored = self.api.thumbnail_scores(count) or []
            except (ValueError, OSError):
                scored = []
        times = [int(item["ms"]) for item in sorted(scored, key=lambda item: -float(item.get("score", 0)))
                 if isinstance(item, dict) and "ms" in item]
        times = [ms for ms in times if usable(ms)]
        if len(times) < 3:
            times += [ms for ms in (start + duration * step // (count + 1) for step in range(1, count + 1))
                      if usable(ms) and ms not in times]
        if not times:
            raise PublishError("Every frame looked at shows a generated picture; a thumbnail is made only from your "
                               "own frames. Choose a picture file instead.")
        return times[:count]

    def make_thumbnails(self, plan: dict, progress=None, cancel=None, editor=None) -> list[dict]:
        """The three thumbnails A / B / C (a job: frames are rendered and pictures made): the candidate frames
        rendered with api.frame, rated and composed by thumbnail_composer, saved beside the export (PNG, or JPEG
        over YouTube's limit, platforms.YOUTUBE_RULES). The variants are kept in the package
        ("thumbnail_variants") for ``choose_thumbnail``."""
        composer = _thumbnail_composer()
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        package_id = plan["package_id"]
        store.get(package_id)
        height = 1920 if plan["shape"] == "vertical" else 720
        work = Path(plan["work"])
        candidates = []
        times = self.thumbnail_times(plan, editor)
        for index, ms in enumerate(times):
            _stop_if_cancelled(cancel)
            _report(progress, 40 * index / max(1, len(times)), "Rendering the frames for the thumbnails...")
            try:
                candidates.append((ms, view.frame(ms, work / "frames" / f"{ms}.png", height=height)))
            except (ValueError, OSError) as error:
                self._log(f"The frame at {ms} ms could not be made for a thumbnail: {error}")
        if not candidates:
            raise PublishError("No frame of the video could be rendered for a thumbnail.")
        _stop_if_cancelled(cancel)
        try:
            made = composer.compose_variants(
                candidates, plan["folder"], package_id, shape=plan["shape"], title=plan["title"],
                titles=plan.get("titles"), kit=plan.get("kit"),
                limit_bytes=int(platforms.YOUTUBE_RULES["thumbnail_bytes"]), no_faces=plan["no_faces"],
                detector_factory=self.thumbnail_detector_factory, face_model=plan.get("face_model") or None,
                model=self.thumbnail_person_model, segmenter_factory=self.thumbnail_segmenter_factory,
                progress=_scaled(progress, 40, 60, "Making the three thumbnails..."), work_dir=work)
        except (ValueError, OSError, ImportError) as error:   # ThumbnailError and MediaError are ValueErrors.
            raise PublishError(f"The thumbnails could not be made: {error}") from error
        variants = [{"label": item["label"], "path": item["path"], "layout": item["layout"],
                     "background": item["background"], "title": item["title"], "ms": int(item["ms"]),
                     "why": item["frame_why"], "subject": item["subject"] is not None,
                     "checks": [{"check": check["check"], "ok": bool(check["ok"]), "message": check["message"]}
                                for check in item["checks"]]} for item in made]
        store.update(package_id, thumbnail_variants=variants, thumbnail_title=plan["title"], thumbnail_test=False)
        return variants

    def choose_thumbnail(self, package_id: str, label: str, *, test_compare: bool = False, others=(),
                         editor=None) -> dict:
        """The owner's thumbnail: variant ``label`` (A, B or C) of the package becomes its picture (sent with the
        upload; a TikTok cover takes the variant's frame time), also for ``others`` of the same shape. With
        ``test_compare`` the YouTube approval lists one line for YouTube Studio: upload all three in Test &
        Compare (the API cannot start a test)."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        package = store.get(package_id)
        variants = list(package.get("thumbnail_variants") or [])
        chosen = next((item for item in variants if item.get("label") == label), None)
        if chosen is None:
            raise PublishError("Make the three thumbnails first, then choose A, B or C.")
        if not Path(chosen["path"]).is_file():
            raise PublishError(f"The thumbnail picture {chosen['path']} is missing; make the thumbnails again.")

        def vertical(item: dict) -> bool:
            return int(item.get("height") or 0) > int(item.get("width") or 0)
        updated = {}
        for ident in [package_id, *[str(other) for other in others or [] if str(other) != package_id]]:
            target = store.get(ident)
            if vertical(target) != vertical(package):
                continue
            if target["state"] in ("uploading", "uploaded"):
                continue
            changes = {"thumbnail_path": chosen["path"], "thumbnail_label": label,
                       "thumbnail_ms": max(0, int(chosen["ms"]) - int(target.get("offset_ms", 0) or 0)),
                       "thumbnail_test": bool(test_compare) and ident == package_id}
            if ident == package_id:
                changes["thumbnail_variants"] = variants
            target = {**target, **changes}
            findings = [item for item in target.get("findings") or [] if item.get("id") != TEST_COMPARE_ID]
            changes["findings"] = findings + self._thumbnail_reminders(target)
            updated[ident] = store.update(ident, **changes)
        return updated[package_id]

    @staticmethod
    def _thumbnail_reminders(package: dict) -> list[dict]:
        """The Studio checklist line for Test & Compare (never blocking): a YouTube package whose owner chose to
        upload all three variants."""
        variants = [item for item in package.get("thumbnail_variants") or [] if item.get("path")]
        if not (package.get("thumbnail_test") and package.get("platform") == "youtube" and len(variants) > 1):
            return []
        names = ", ".join(Path(item["path"]).name for item in variants)
        folder = Path(variants[0]["path"]).parent
        item = checks.finding(
            "thumbnail", TEST_COMPARE_ID,
            f"Upload these three in Test & Compare (YouTube Studio > Content > this video > Thumbnail > Test & "
            f"Compare): {names}, in {folder}. Thumbnail {package.get('thumbnail_label') or 'A'} goes up with the "
            "video; the API cannot start a test.", "No API does this: it is yours to do, or to skip.", ok=True)
        item["reminder"] = True
        return [item]

    # -- the model --------------------------------------------------------------------------------
    def needs_free_tier_notice(self, provider_id: str = "") -> bool:
        if self.api.settings.get("free_tier_notice_shown", False):
            return False
        if not provider_id:
            try:
                provider_id = str((self.api.providers.choice(TASK) or {}).get("provider", ""))
            except (ValueError, AttributeError):
                provider_id = ""
        return "gemini" in provider_id.lower() or "google" in provider_id.lower()

    def mark_free_tier_notice_shown(self) -> None:
        self.api.settings.set("free_tier_notice_shown", True)

    def _leaves_pc(self, provider_id: str) -> bool:
        try:
            listed = self.api.providers.list()
        except (ValueError, AttributeError):
            return True
        return any(item.get("id") == provider_id and item.get("leaves_pc") for item in listed or [])

    def model_ready(self) -> None:
        """On the UI thread, before Write with the model's job. With Extension API v2.5 the model is the one the
        open video's Local / Paid / Mixed mode routes the task to, held to the video's budget
        (api.providers.for_video; a refusal is a sentence and nothing is sent). On an older core: the model of the
        extension's choice, where a paid provider may ask the owner's consent; the free-tier notice is shown once
        (as a refusal sentence: pressing again goes on)."""
        providers = getattr(self.api, "providers", None)
        if providers is None:
            raise PublishError("This Cutroom gives extensions no model providers; update Cutroom Local.")
        for_video = getattr(providers, "for_video", None)
        if callable(for_video):   # Extension API v2.5: the video's Local / Paid / Mixed mode and its budget apply.
            try:
                made = for_video(TASK)
            except ValueError as error:
                raise PublishError(str(error)) from error
            self._provider = made["provider"]
            self._provider_id = str((made.get("choice") or {}).get("provider", ""))
            return
        try:
            provider_id = str((providers.choice(TASK) or {}).get("provider", ""))
        except ValueError as error:
            raise PublishError(f"The model choice could not be read ({error}).") from error
        if self.needs_free_tier_notice(provider_id):
            self.mark_free_tier_notice_shown()
            raise PublishError(f"{FREE_TIER_NOTICE} Press Write with the model again to send the transcript.")
        try:
            self._provider = providers.make(TASK)
        except ValueError as error:
            raise PublishError(str(error)) from error
        self._provider_id = provider_id

    def write_with_model(self, package_id: str, editor=None, *, provider=None) -> dict:
        """A title, a description and tags from the package's transcript (or its captions), through the model
        made by ``model_ready`` (a local model is made here when it was not). Changes nothing: the panel shows
        the words for editing."""
        package = self.store(editor).get(package_id)
        material = str(package.get("transcript") or "").strip()
        if not material:
            captions = (package.get("facts") or {}).get("captions") or []
            material = "\n".join(str(item.get("text", "")) for item in captions if str(item.get("text", "")).strip())
        if not material:
            raise PublishError("There is no transcript or caption on the timeline to write from: transcribe the talk "
                               "first (Captions), or write the title yourself.")
        provider = provider or self._provider
        if provider is None:
            try:
                provider_id = str((self.api.providers.choice(TASK) or {}).get("provider", ""))
            except (ValueError, AttributeError) as error:
                raise PublishError("This Cutroom gives extensions no model providers; update Cutroom Local.") \
                    from error
            if self._leaves_pc(provider_id) or self.needs_free_tier_notice(provider_id):
                raise PublishError("The chosen model sends the transcript off this PC, which you allow first: press "
                                   "Write with the model again from the Publish panel.")
            try:
                provider = self.api.providers.make(TASK)
            except ValueError as error:
                raise PublishError(str(error)) from error
        chapters = chapters_text(package.get("chapters"))
        prompt = (f"Platform: {package['platform']}. The video is {checks.clock(package.get('duration_ms', 0))} long; "
                  f"its working title is '{package.get('title', '')}'."
                  + (f"\nIts chapters:\n{chapters}" if chapters else "")
                  + f"\n\nTranscript:\n{material[:TRANSCRIPT_CHARS]}")
        try:
            answer = provider.complete_json(WRITE_SYSTEM, prompt, WRITE_SCHEMA)
        except (ValueError, RuntimeError, OSError) as error:
            raise PublishError(f"The model did not answer ({error}); try again or write the texts yourself.") \
                from error
        answer = answer if isinstance(answer, dict) else {}
        title = re.sub(r"[<>]", "", re.sub(r"\s+", " ", str(answer.get("title") or ""))).strip()[:100]
        description = re.sub(r"[<>]", "", str(answer.get("description") or "")).strip()[:4500]
        tags = clean_tags(answer.get("tags") or [])[:15]
        if not (title or description or tags):
            raise PublishError("The model wrote nothing usable; try again or write the texts yourself.")
        return {"title": title, "description": description, "tags": tags}

    # -- check, export, upload ------------------------------------------------------------------------
    def _outgoing(self, package: dict, platform, view: HostView | None = None) -> dict:
        """The package as a platform receives it: the final description (on YouTube with the links to the owner's
        other videos, linking.py, and the titles in other languages), the TikTok caption, the account's limits."""
        outgoing = dict(package)
        if view is not None and package.get("platform") == "youtube" and package.get("link"):
            try:
                outgoing["links"] = self.linking.description_lines(view, package)
                outgoing["localizations"], outgoing["default_language"] = \
                    self.linking.localizations(package, outgoing["links"])
            except (PublishError, OSError, ValueError) as error:
                outgoing["links"], outgoing["localizations"] = [], {}
                outgoing["default_language"] = ""
                self._log(f"The links of '{package.get('title', '')}' could not be read: {error}")
        outgoing["description"] = final_description(outgoing)
        outgoing["caption"] = tiktok_caption(package)
        outgoing["for_platform"] = package["platform"]
        outgoing["contains_ai"] = checks.ai_label(package, package.get("facts") or {})
        if platform.needs_sign_in and package.get("channel"):
            account = next((item for item in platform.accounts() if item.get("id") == package["channel"]), {})
            if account.get("max_seconds"):
                outgoing["max_seconds"] = account["max_seconds"]
        return outgoing

    def _context(self, view: HostView, package: dict, platform) -> "checks.Context":
        account = {}
        if platform.needs_sign_in and package.get("channel"):
            account = next((item for item in platform.accounts() if item.get("id") == package["channel"]), {})
        file = str(package.get("file") or "")
        return checks.Context(
            package=self._outgoing(package, platform, view), facts=dict(package.get("facts") or {}),
            platform=package["platform"], limits=dict(platform.LIMITS) if platform.online else {},
            export_file=file if file and Path(file).is_file() else "",
            export_error=str(package.get("export_error", "")),
            duration_ms=int(package.get("duration_ms", 0) or 0), width=int(package.get("width", 0) or 0),
            height=int(package.get("height", 0) or 0), loudness=view.loudness,
            library_audio=(package.get("facts") or {}).get("library_audio", {}),
            offset_ms=int(package.get("offset_ms", 0) or 0), long_uploads=str(account.get("long_uploads", "")),
            policy_checked=bool(package.get("policy_checked", True)),
            originality=self._originality_inputs(view, package))

    # -- the originality guard (originality.py; checks reused_content and repetitive) ------------------------
    def originality_store(self, editor=None, view: HostView | None = None):
        """Who recorded each source file and the strict-blocking choice (``<data_dir>/originality.json``)."""
        return checks.originality.OwnershipStore((view or self.view(editor)).data_dir)

    def _originality_inputs(self, view: HostView, package: dict) -> dict:
        """The guard's inputs for a package: the ownership marks, strict blocking, the week's uploads to compare."""
        try:
            inputs = self.originality_store(view=view).inputs()
            inputs["history"] = checks.originality.history_of(PackageStore(view.data_dir).all(), package)
        except (OSError, ValueError, TypeError) as error:
            self._log(f"The originality guard's records could not be read: {error}")
            return {}
        return inputs

    def set_source_ownership(self, path: str, ownership: str, name: str = "", editor=None) -> dict:
        """The owner's answer for one source file: "own" (my own recording), "permission" (another scholar's talk -
        with permission), "other" (another scholar's talk) or "" (not set: counted as another scholar's talk)."""
        try:
            return self.originality_store(editor).set(path, ownership, name)
        except (ValueError, OSError) as error:
            raise PublishError(f"Who recorded it could not be saved: {error}") from error

    def set_originality_strict(self, on: bool, editor=None) -> dict:
        """Strict blocking: an originality warning must be ticked "Upload anyway" before the approval."""
        try:
            return self.originality_store(editor).set_strict(on)
        except OSError as error:
            raise PublishError(f"The choice could not be saved: {error}") from error

    def originality(self, package_id: str, editor=None) -> dict:
        """The package's originality report as its last check made it ({} before a check)."""
        package = self.store(editor).get(package_id)
        for item in package.get("findings") or []:
            if item.get("check") == "reused_content" and isinstance(item.get("originality"), dict):
                return deepcopy(item["originality"])
        return {}

    def recheck_originality(self, package_id: str, editor=None) -> list[dict]:
        """Only the two originality checks again (quick: no export is read), after the owner marked a source or
        changed strict blocking; the other findings stay as they are."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        package = store.get(package_id)
        names = ("reused_content", "repetitive")
        fresh = checks.run_all(self._context(view, package, self.platform(package["platform"], view)), only=names)
        old = list(package.get("findings") or [])
        place = next((index for index, item in enumerate(old) if item.get("check") in names),
                     next((index for index, item in enumerate(old) if item.get("check") not in checks.CHECKS),
                          len(old)))
        kept = [item for item in old if item.get("check") not in names]
        place = min(place, len(kept))
        findings = kept[:place] + fresh + kept[place:]
        store.update(package_id, findings=findings)
        return findings

    def _run_checks(self, view: HostView, store: PackageStore, package: dict, progress=None, cancel=None) -> list:
        _stop_if_cancelled(cancel)
        platform = self.platform(package["platform"], view)
        _report(progress, 0, "Checking the package...")
        findings = checks.run_all(self._context(view, package, platform))
        try:     # Internal linking's reminders (never blocking): the long video first, the Studio checklist.
            findings += self.linking.findings(view, package)
        except (PublishError, OSError, ValueError) as error:
            self._log(f"The linking reminders could not be made: {error}")
        findings += self._thumbnail_reminders(package)   # Test & Compare's Studio line, when chosen.
        _stop_if_cancelled(cancel)
        state = package["state"]
        if state in ("draft", "checked"):
            state = "checked"
        store.update(package["id"], findings=findings, checked_at=_now(), state=state)
        _report(progress, 100, "Checked.")
        return findings

    def check(self, package_id: str, progress=None, cancel=None, editor=None) -> list[dict]:
        """The eight checks on the package (the export's loudness and frames once it is exported); the findings
        are kept in the package. Reads the package and the exported file only (safe in a job)."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        return self._run_checks(view, store, store.get(package_id), progress, cancel)

    def _export_settings(self, package: dict) -> dict:
        settings = {"target": package["target"]} if package.get("target") else {}
        extra = {key: value for key, value in dict(package.get("export") or {}).items() if key in EXPORT_KEYS}
        settings.update(extra)
        settings.update({"fast": True, "range": package.get("range", "all"), "overwrite": True})
        return settings

    def export(self, package_id: str, progress=None, cancel=None, editor=None) -> Path:
        """Render the package's video (api.export with its target; the content policy's final check inside) into
        ``<data_dir>/exports/<id>.mp4``. Slow: run it in a job."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        return self._export(view, store, store.get(package_id), progress, cancel)

    def _export(self, view: HostView, store: PackageStore, package: dict, progress=None, cancel=None) -> Path:
        _stop_if_cancelled(cancel)
        out = view.data_dir / "exports" / f"{package['id']}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        _report(progress, 0, "Exporting the video...")
        try:
            written = view.export(self._export_settings(package), out,
                                  _scaled(progress, 0, 100, "Exporting the video"), cancel)
        except InterruptedError:
            store.update(package["id"], state="failed", error="Cancelled during the export; press Retry to start "
                                                                "again.")
            raise
        except (ValueError, OSError) as error:
            if cancel is not None and cancel.is_set():
                store.update(package["id"], state="failed", error="Cancelled during the export; press Retry to start "
                                                                    "again.")
                raise InterruptedError("Cancelled.") from error
            message = str(error) or type(error).__name__
            if checks.is_policy_refusal(message):
                findings = checks.content_policy(checks.Context(package=package, export_error=message))
                store.update(package["id"], export_error=message, findings=findings, checked_at=_now(),
                             state="checked", file="", error=message)
                raise PublishError(message) from error
            store.update(package["id"], state="failed", error=f"The export failed: {message}", export_error="")
            raise PublishError(f"The export failed: {message}") from error
        store.update(package["id"], file=str(written), exported_at=_now(), export_error="", state="exported",
                     error="", upload_session="")
        _report(progress, 100, "Exported.")
        return Path(written)

    def _thumbnail(self, view: HostView, package: dict) -> tuple[str, str]:
        """(the thumbnail picture for the upload, a note): the owner's picture, else the frame at thumbnail_ms; a
        picture over YouTube's limit (50 MB since 14 Sep 2026, platforms.YOUTUBE_RULES) becomes a JPEG."""
        folder = view.data_dir / "thumbnails"
        folder.mkdir(parents=True, exist_ok=True)
        chosen = str(package.get("thumbnail_path") or "")
        try:
            if chosen:
                if not Path(chosen).is_file():
                    return "", f"The thumbnail picture {chosen} is missing; the platform's own frame is used."
                target = folder / f"{package['id']}{Path(chosen).suffix.lower()}"
                shutil.copyfile(chosen, target)
            else:
                at = int(package.get("thumbnail_ms", 0) or 0) + int(package.get("offset_ms", 0) or 0)
                target = view.frame(at, folder / f"{package['id']}.png", height=720)
        except (ValueError, OSError) as error:
            return "", f"The thumbnail could not be made ({error}); the platform's own frame is used."
        if Path(target).suffix.lower() == ".webp":   # The platforms take JPEG and PNG: a WebP becomes a JPEG.
            converted = _as_jpeg(Path(target))
            if converted is None:
                return "", "The WebP thumbnail could not be converted; the platform's own frame is used."
            target = converted
        if Path(target).stat().st_size > platforms.YouTube.LIMITS["thumbnail_bytes"]:
            target = _as_jpeg(Path(target)) or target
        return str(target), ""

    def _upload(self, view: HostView, store: PackageStore, package: dict, file: Path, progress=None,
                cancel=None) -> dict:
        platform = self.platform(package["platform"], view)
        thumbnail, note = self._thumbnail(view, package)
        outgoing = self._outgoing(package, platform, view)
        outgoing["thumbnail_file"] = thumbnail
        store.update(package["id"], state="uploading", error="")
        _stop_if_cancelled(cancel)

        def remember(session: str) -> None:
            store.update(package["id"], upload_session=session)
        try:
            result = platform.upload(outgoing, file, progress, cancel,
                                     private_only=self.private_only(platform.id, platform), on_session=remember)
        except InterruptedError:
            store.update(package["id"], state="failed", error="Cancelled during the upload; press Retry to go on.")
            raise
        except PublishError as error:
            store.update(package["id"], state="failed", error=str(error))
            raise
        except OSError as error:
            message = f"The upload stopped ({error}); press Retry to go on."
            store.update(package["id"], state="failed", error=message)
            raise PublishError(message) from error
        notes = ([note] if note else []) + list(result.get("notes", []) or [])
        done = "written" if result.get("manual") else "uploaded"
        store.update(package["id"], state=done, video_id=str(result.get("id", "")),
                     url=str(result.get("url", "")), folder=str(result.get("folder", "")), notes=notes,
                     upload_session="", error="",
                     sent_privacy=str(result.get("privacy", "")))
        if package.get("link") and package["platform"] == "youtube" and result.get("id"):
            # The upload stands; the extras (playlist, caption tracks, older videos' links) are notes and a
            # checklist. Nothing here may fail the upload.
            try:
                extra = self.linking.after_upload(view, {**package, "sent_privacy": str(result.get("privacy", ""))},
                                                  result, platform)
            except (PublishError, OSError, ValueError) as error:
                extra = {"notes": [f"The links to your other videos were not made ({error})."], "checklist": []}
            notes += extra["notes"]
            store.update(package["id"], notes=notes, checklist=list(extra["checklist"]))
        return {"state": done, "id": str(result.get("id", "")), "url": str(result.get("url", "")),
                "folder": str(result.get("folder", "")), "privacy": str(result.get("privacy", "")), "notes": notes}

    def publish(self, package_id: str, upload_anyway=(), progress=None, cancel=None, editor=None, *,
                reuse_export: bool = False) -> dict:
        """The owner's Export and Publish: export (fresh), check, upload - one job. Refused while a check fails
        unless its id is in ``upload_anyway`` (never the content policy); the findings stay in the package."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        package = store.get(package_id)
        if package["state"] == "uploading":
            raise PublishError("This package is uploading already.")
        if package["state"] in DONE_STATES:
            where = package.get("url") or package.get("folder") or "the platform"
            raise PublishError(f"This package is published already ({where}); prepare a new one to publish again.")
        platform = self.platform(package["platform"], view)
        if platform.needs_sign_in:
            platform.account(package.get("channel", ""))   # Signed in? Asked before anything is exported.
            if not platform.has_client():
                raise PublishError(f"Set up the {platform.title} app keys first (Accounts in the Publish panel).")
        allowed = [str(ident) for ident in upload_anyway or ()]
        package = store.update(package_id, approved=True, upload_anyway=allowed, error="")
        file = Path(package["file"]) if package.get("file") else None
        if not (reuse_export and file is not None and file.is_file()):
            file = self._export(view, store, package, _scaled(progress, 0, 60, "Exporting the video"), cancel)
            package = store.get(package_id)
        findings = self._run_checks(view, store, package, _scaled(progress, 60, 5, "Checking"), cancel)
        stopping = checks.blocking(findings, allowed)
        if stopping:
            first = stopping[0]
            more = f" ({len(stopping) - 1} more finding(s) are open.)" if len(stopping) > 1 else ""
            tail = ("It cannot be overridden: fix it." if not first.get("overridable", True)
                    else "Fix it, or tick Upload anyway for it.")
            raise PublishError(f"Not uploaded: {first['message']} {tail}{more}")
        return self._upload(view, store, store.get(package_id), file, _scaled(progress, 65, 35, "Uploading"),
                            cancel)

    def retry(self, package_id: str, progress=None, cancel=None, editor=None) -> dict:
        """A failed package again: the upload resumes with the rendered file (YouTube's session where it stopped);
        a failed or missing export is made again. The owner's earlier "upload anyway" ticks stand."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        package = store.get(package_id)
        if package["state"] != "failed":
            raise PublishError(f"Only a failed package can be retried; this one is {package['state']}.")
        if not package.get("approved"):
            raise PublishError("This package was never sent by you; press Export and Publish for it.")
        return self.publish(package_id, package.get("upload_anyway", []), progress, cancel, editor,
                            reuse_export=True)

    def write_folder(self, package_id: str, progress=None, cancel=None, editor=None) -> str:
        """The upload package of any package written to a folder (the fallback beside an online upload before the
        app's approval, question 30): exported if needed; the package's state stays."""
        view = self.view(editor)
        store = PackageStore(view.data_dir)
        package = store.get(package_id)
        file = Path(package["file"]) if package.get("file") else None
        if file is None or not file.is_file():
            file = self._export(view, store, package, _scaled(progress, 0, 80, "Exporting the video"), cancel)
            package = store.get(package_id)
        folder_platform = self.platform("folder", view)
        thumbnail, _note = self._thumbnail(view, package)
        outgoing = self._outgoing(package, folder_platform, view)
        outgoing["thumbnail_file"] = thumbnail
        result = folder_platform.upload(outgoing, file, _scaled(progress, 80, 20, "Writing the folder"), cancel)
        store.update(package_id, folder=result["folder"])
        return result["folder"]

    # -- the command handlers (editor given: the host's, or the fixture's) -----------------------------
    @staticmethod
    def _dry(editor) -> bool:
        return getattr(editor, "_command_source", "") == "dry_run"

    def cmd_prepare(self, editor, platform: str = "folder", title: str = "", description: str = "", tags=None,
                    privacy: str = "private", schedule: str = "", target: str = "", thumbnail_ms=None,
                    ai_media: str = "auto") -> dict:
        options = {"title": title, "description": description, "tags": list(tags or []), "privacy": privacy,
                   "schedule": schedule, "target": target, "thumbnail_ms": thumbnail_ms, "ai_media": ai_media}
        if self._dry(editor):
            return {"package_id": "", "dry_run": True, "would": f"prepare a {platform} package"}
        package = self.prepare(platform, options, editor=editor)
        return {"package_id": package["id"], "package": _brief(package)}

    def cmd_check(self, editor, package_id: str) -> list:
        if self._dry(editor):
            return []
        return self.check(package_id, editor=editor)

    def cmd_upload(self, editor, package_id: str, upload_anyway=None) -> dict:
        view = self.view(editor)
        package = PackageStore(view.data_dir).get(package_id)
        platform = self.platform(package["platform"], view)
        if platform.online and not package.get("approved"):
            raise PublishError(f"Uploading to {platform.title} waits for you: press Export and Publish in the Publish "
                               f"panel (the package '{package['title']}' is ready there). A command never sends a "
                               "video you did not approve.")
        if self._dry(editor):
            return {"state": package["state"], "dry_run": True, "would": f"upload '{package['title']}' to "
                                                                         f"{platform.title}"}
        result = self.publish(package_id, list(upload_anyway or []), editor=editor,
                              reuse_export=package["state"] == "failed")
        return {"state": result["state"], "id": result["id"], "url": result["url"], "folder": result["folder"]}

    def cmd_list(self, editor) -> list:
        return [_brief(package) for package in self.packages(editor)]

    def command_specs(self) -> list[dict]:
        """The four command-layer commands with handlers and examples on the fixture "publishing" (the folder
        platform; the project never changes, the extension's own data does)."""
        goals = ["shorts", "clean talk", "documentary"]
        return [
            {"id": "publish.prepare", "title": "Prepare publish package",
             "description": "Make a publish package for YouTube, TikTok or a folder from the open sequence: the "
                            "title (the project's name by default), description, tags, chapters from the markers, "
                            "the Asset Hub's credits, privacy (private by default), schedule, the export target by "
                            "the sequence's shape and the thumbnail frame. Nothing is exported or sent; the owner "
                            "approves it in the Publish panel. The project does not change.",
             "use_when": "A finished edit should end with a publish draft waiting for the owner's approval.",
             "params": [_param("platform", "str", False, "youtube, tiktok, instagram, facebook or folder (Instagram "
                                                         "and Facebook: a manual export until the Meta accounts "
                                                         "exist).", "folder", PLATFORM_IDS),
                        _param("title", "str", False, "The title; the project's name when empty.", ""),
                        _param("description", "str", False, "The description (chapters and credits are added).", ""),
                        _param("tags", "list", False, "Search tags.", []),
                        _param("privacy", "str", False, "private, unlisted or public (always sent; TikTok keeps "
                                                        "it private until its app audit).", "private", PRIVACY),
                        _param("schedule", "str", False, "An ISO time to publish at (YouTube), or empty.", ""),
                        _param("target", "str", False, "An export target name; by the sequence's shape when empty.",
                               ""),
                        _param("thumbnail_ms", "int", False, "The thumbnail frame's time; the playhead when empty.",
                               None),
                        _param("ai_media", "str", False, "The AI-made label: auto (on when a generated picture is "
                                                         "on the timeline), yes or no.", "auto", AI_MEDIA)],
             "result": "package_id and the package (state draft)",
             "reversible": False, "destructive": False, "goals": goals, "handler": self.cmd_prepare,
             "example": {"fixture": "publishing", "args": {"platform": "folder", "title": "Test"}, "expect": "same"}},
            {"id": "publish.check", "title": "Check publish package",
             "description": "The pre-publish checks of a package: loudness of the export, caption spelling, unsafe "
                            "zones, black frames, missing assets, the platform's limits, music licences, the "
                            "content policy, the AI-made label, a Short over one minute with sound that is not "
                            "the owner's, and the automatic-dubbing reminder for recitation; each finding with a "
                            "sentence and its fix. Changes nothing in the project.",
             "use_when": "Before the owner publishes a package, to list what needs fixing.",
             "params": [_param("package_id", "str", True, "The package's id (from publish.prepare or publish.list).")],
             "result": "a list of findings: id, check, message, fix, at_ms, overridable (ok for a passed check)",
             "reversible": False, "destructive": False, "goals": goals, "handler": self.cmd_check,
             "example": {"fixture": "publishing", "args": {"package_id": "@package"}, "expect": "same"}},
            {"id": "publish.upload", "title": "Upload publish package",
             "description": "Export, check and upload a package: a folder package is written to the extension's "
                            "packages folder; an online one is sent only when the owner approved it in the Publish "
                            "panel (a retry), private until the platform approves the app. Refused while a check "
                            "fails unless its id is in upload_anyway (never the content policy). The project does "
                            "not change.",
             "use_when": "A folder package should be written, or an approved upload retried.",
             "params": [_param("package_id", "str", True, "The package's id."),
                        _param("upload_anyway", "list", False, "Finding ids the owner accepts.", [])],
             "result": "state, id and url on the platform, or the folder",
             "reversible": False, "destructive": False, "goals": [], "handler": self.cmd_upload,
             "example": {"fixture": "publishing",
                         "args": {"package_id": "@package", "upload_anyway": ["spelling:wacthing", "loudness"]},
                         "expect": "same"}},
            {"id": "publish.list", "title": "List publish packages",
             "description": "The publish queue: every package with its platform, title and state (draft, checked, "
                            "exported, uploading, uploaded, failed) and its URL or folder. Changes nothing.",
             "use_when": "To see what is waiting for approval or what was published.",
             "params": [], "result": "a list of packages: id, platform, title, state, url, folder",
             "reversible": False, "destructive": False, "goals": goals, "handler": self.cmd_list,
             "example": {"fixture": "publishing", "args": {}, "expect": "same"}},
        ]

    def register(self) -> None:
        """The fixture and the four commands on the api (Extension API v2.1)."""
        self.api.register_fixture("publishing", self.fixture)
        for spec in self.command_specs():
            self.api.register_command(spec)

    # -- the fixture --------------------------------------------------------------------------------
    def fixture_editor(self, in_out: tuple[int, int] | None = None):
        """The basic command fixture with a picture until 32 s (the photo after the talk), a "Captions" track with
        one caption that holds a misspelling, two markers (12 s, 22 s), the playhead at 2 s, its own temporary data
        folder and spelling memory and a small export; ``in_out`` (start, end ms): the Timeline In / Out. No
        window, no network."""
        from command_fixtures import basic
        from effects import Graphic
        from project import Editor
        editor, refs = basic()
        photo_clip = editor.add_clip(refs["photo"], "v1", start_ms=20000, in_ms=0, duration_ms=12000)
        track = editor.add_track("Video")
        editor.rename_track(track, "Captions")
        caption = editor.add_graphic(Graphic(kind="text", text=FIXTURE_CAPTION, x=160, y=860, width=1600, height=140,
                                             font_size=56), track, 6000, 3000, name="Caption")
        markers = [editor.add_marker(at, name) for at, name in FIXTURE_MARKERS]
        if in_out is not None:
            editor.set_timeline_range(int(in_out[0]), int(in_out[1]))
        folder = Path(tempfile.mkdtemp(prefix="cutroom-publishing-fixture-"))
        _FIXTURE_DIRS.append(folder)
        fresh = Editor(editor.project)  # A clean history: the example starts from here.
        fresh.publishing_data = folder
        fresh.publishing_spellings = deepcopy(FIXTURE_SPELLINGS)
        fresh.publishing_export = dict(FIXTURE_EXPORT)
        fresh.playhead_ms = 2000
        refs.update({"photo_clip": photo_clip, "captions_track": track, "caption": caption,
                     "part_two": markers[0], "part_three": markers[1]})
        return fresh, refs

    def fixture(self):
        """The command fixture "publishing": the fixture editor with the Timeline In / Out on FIXTURE_IN_OUT and one
        prepared folder package of that window ("@package"; publish.upload exports 2 s, not the whole timeline)."""
        editor, refs = self.fixture_editor(in_out=FIXTURE_IN_OUT)
        package = self.prepare("folder", {"title": "Fixture video", "range": "in-out"}, editor=editor)
        refs["package"] = package["id"]
        return editor, refs


def _ai_media(value) -> str:
    """The package's AI-made media choice: "auto" (the label follows the generated media on the timeline), "yes" or
    "no" (the owner's word for this video); True / False are "yes" / "no"."""
    if value is None or value == "":
        return "auto"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if str(value) not in checks.AI_MEDIA:
        raise PublishError(f"AI-made media is auto, yes or no, not '{value}'.")
    return str(value)


def _brief(package: dict) -> dict:
    """A package for a command's answer: what a plan or a log needs, without the stored facts."""
    keys = ("id", "platform", "channel", "title", "state", "privacy", "schedule", "target", "chapters", "credits",
            "tags", "hashtags", "duration_ms", "video_id", "url", "folder", "error")
    return {key: deepcopy(package.get(key)) for key in keys}


TEST_COMPARE_ID = "thumbnail:test_compare"   # The approval's Studio line for the three thumbnails.


def _thumbnail_composer():
    """The core's thumbnail_composer (Cutroom 0.5 and later); a sentence when this Cutroom has none."""
    try:
        import thumbnail_composer
    except ImportError as error:
        raise PublishError("This Cutroom cannot make thumbnails (thumbnail_composer is missing); update Cutroom "
                           "Local, or choose a frame or a picture.") from error
    return thumbnail_composer


def generated_spans(project, records) -> list[list[int]]:
    """[start, end] timeline spans of the clips whose picture the asset library records as generated (``records``:
    {library id: ...}, the package's facts["library_generated"]); [] without a project or records."""
    if project is None or not records:
        return []
    generated = set()
    for source in getattr(project, "sources", []) or []:
        graphic = getattr(source, "graphic", None)
        path = str(graphic.text) if getattr(source, "media_type", "") == "Graphic" and graphic is not None \
            and getattr(graphic, "kind", "") == "image" else str(getattr(source, "path", "") or "")
        if checks.library_file(path) in records:
            generated.add(source.id)
    return sorted([int(clip.start_ms), int(clip.start_ms + clip.duration_ms)]
                  for clip in getattr(project, "clips", []) or []
                  if clip.source_id in generated and not getattr(clip, "is_group", False))


def _as_jpeg(path: Path) -> Path | None:
    """A picture as a JPEG beside it (quality 88), for a thumbnail over YouTube's limit; None when Qt cannot."""
    try:
        from PySide6.QtGui import QImage
    except ImportError:
        return None
    image = QImage(str(path))
    target = path.with_suffix(".jpg")
    if image.isNull() or not image.save(str(target), "JPG", 88):
        return None
    return target


def run_self_check(api) -> dict:
    """The Self-Test's install check (no network, no sign-in): on the fixture "publishing" a folder package is
    prepared (its chapters from the two markers with the 0:00 Intro) and checked (the misspelling its own memory
    knows is found); through the host a small folder package is prepared, exported with api.export, checked (the
    export's loudness measured with api.analyze_loudness), written to its folder, listed and removed again."""
    pub = Publisher(api, platforms.FakeTransport())   # Nothing can reach the network from the check.
    store = None
    package_id = ""
    folder = ""
    try:
        editor, _refs = pub.fixture_editor()
        fixture_package = pub.prepare("folder", {"title": "Self-check"}, editor=editor)
        chapters = [item["title"] for item in fixture_package["chapters"]]
        if chapters != ["Intro", *(name for _at, name in FIXTURE_MARKERS)]:
            return {"ok": False, "detail": f"The fixture's chapters came out as {chapters}."}
        fixture_findings = pub.check(fixture_package["id"], editor=editor)
        if "spelling:wacthing" not in {item["id"] for item in fixture_findings}:
            return {"ok": False, "detail": "The check did not find the fixture caption's known misspelling."}
        host = pub.prepare("folder", {"title": "Cutroom self-check", "export": dict(SELF_CHECK_EXPORT)})
        package_id = host["id"]
        store = pub.store()
        pub.export(package_id)
        findings = pub.check(package_id)
        measured = next((item for item in findings if item["check"] == "loudness"), None)
        if measured is None:
            return {"ok": False, "detail": "The export's loudness was not measured."}
        accepted = [item["id"] for item in findings if not item.get("ok") and item.get("overridable", True)]
        result = pub.publish(package_id, accepted, reuse_export=True)
        folder = result["folder"]
        written = sorted(path.name for path in Path(folder).iterdir())
        if "metadata.json" not in written or "description.txt" not in written or len(written) < 3:
            return {"ok": False, "detail": f"The folder package holds {written}."}
        listed = [item for item in pub.packages() if item["id"] == package_id]
        if not listed or listed[0]["state"] != "uploaded":
            return {"ok": False, "detail": "The written package is not listed as uploaded."}
    except Exception as error:  # noqa: BLE001 - the check reports, it never crashes the Self-Test
        return {"ok": False, "detail": f"{type(error).__name__}: {str(error)[:300]}"}
    finally:
        if package_id:
            try:
                pub.remove(package_id)
            except (PublishError, OSError):
                pass
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    if store is not None and any(item.get("id") == package_id for item in store.all()):
        return {"ok": False, "detail": "The self-check's package could not be removed again."}
    if folder and Path(folder).exists():
        return {"ok": False, "detail": "The self-check's package folder could not be removed again."}
    words = re.sub(r"\.$", "", measured["message"])
    detail = (f"fixture: chapters {', '.join(chapters)}; the known misspelling found; host: exported "
              f"{SELF_CHECK_EXPORT['width']}x{SELF_CHECK_EXPORT['height']} with api.export, loudness measured "
              f"({words}), {len(findings)} check results, wrote the folder package ({len(written)} files), listed "
              "and removed it; no network, no sign-in")
    return {"ok": True, "detail": detail}


__all__ = ["FIXTURE_CAPTION", "FIXTURE_MARKERS", "FREE_TIER_NOTICE", "Package", "PackageStore", "Publisher",
           "PublishError", "TARGETS", "TASK", "VERSION", "chapter_markers", "chapters_from_markers", "chapters_text",
           "clean_hashtags", "transcript_chapters",
           "clean_tags", "core_data_dir", "credits_block", "default_title", "final_description", "flag_spellings",
           "parse_schedule", "run_self_check", "target_for", "tiktok_caption"]
