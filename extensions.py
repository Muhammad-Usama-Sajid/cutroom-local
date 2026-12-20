"""Installable extensions (plugins) for Cutroom Local — API versions 1 and 2.

An extension is a folder (or a .zip of one) containing ``extension.json``:

    {"id": "marker-tools", "name": "Marker Tools", "version": "1.0.0",
     "api_version": 1, "entry": "main.py", "author": "...", "description": "...",
     "permissions": ["commands", "read_project", "edit_project"]}

and the entry Python file defining ``activate(api)``. Extensions are installed
under ``<data_dir>/extensions/<id>/`` and enabled/disabled in
Extensions > Manage Extensions. They are Python code running with the user's
permissions — there is no sandbox — so installation always asks for explicit
trust and shows the declared permissions. The API below is the supported,
versioned surface; anything else is internal and may change.

Version 2 (order of work step 11, docs/EXTENSION_API_V2.md) keeps every v1
call and adds ``cutroom_versions`` (the Cutroom versions the extension
supports, checked at install and at start-up), more permissions (templates,
model_providers, render, panel, media_import, background_jobs, network,
publishing, skills), commands through the command layer, the template library,
the app's model providers, frame rendering, docked panels, media import,
background jobs, a data folder with settings per extension, and a
``self_check(api)`` hook the Self-Test runs. A v1 manifest installs and runs
exactly as before: it cannot declare v2 permissions, so it never reaches v2
services.

Version 2.1 (order of work step 12, docs/ASSET_HUB.md section 1) adds, still
under api_version 2: the extension's own command-layer commands and fixtures
(permission ``command_layer``; the manifest's optional ``command_prefix`` names
their prefix), the content policy's check of a file (``check_media``), the
asset library (permission ``asset_library``), DPAPI-protected secrets for the
extension's own services (``secrets``, under ``network``) and the playhead.

Version 2.2 (order of work step 13, docs/PUBLISHING.md section 1) adds, still
under api_version 2, what the Publishing extension needs: the permission
``publishing`` made real (it was reserved), the app's export of the open
project through Export Media's own work (``export``), the loudness of a file
(``analyze_loudness``), the open sequence's markers, shape, transcript and
caption texts, the misspellings Vidu's memory knows (``spelling_flags``), one
frame of the open project (``frame``) and a web page in the owner's browser
(``open_url``, under ``network``).

Version 2.3 (order of work step 14) adds the open project's best thumbnail frames (``thumbnail_scores``). Version
2.4 (order of work step 15, docs/PHASE_C_SKILLS.md section 1) makes the permission ``skills`` real (it was
reserved): ``api.skills.install(folder)``, ``remove(id)`` and ``list()`` on the owner's skill library. A skill holds
text, example plans and preferences, never code, and grants no permission; an extension replaces and removes only
the skills it installed itself and nobody changed since.

Safety rules enforced here: manifest validation, ids/paths confined to the
extensions folder, zip entries checked for traversal/links and size limits,
every activation and command call isolated (an exception is logged, shown in
the manager and disables the extension for the session), project edits made
through the API are always one undoable Editor change, and reads get a copy.
An extension never gets more than its manifest declares: each call checks its
permission first.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
import importlib.util
import inspect
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
import zipfile

import file_moves

API_VERSION = 2
SUPPORTED_API_VERSIONS = (1, 2)
MANIFEST = "extension.json"
PERMISSIONS = {
    "commands": "Add commands to the Extensions menu",
    "read_project": "Read a copy of the open project (names, clips, effects, markers)",
    "edit_project": "Change the open project; every change is one undoable step",
    "templates": "Create, save, list, delete and export templates and their assets in the template library",
    "model_providers": "Use the app's model providers and stored keys (a paid provider still asks you once)",
    "render": "Render frames of a project or composition to PNG with Cutroom's renderer",
    "panel": "Add a docked panel to the workspace (Window menu)",
    "media_import": "Import files into the Media Bin through the app's import (content policy included)",
    "background_jobs": "Run work on a worker thread with progress and cancel",
    "network": "Talk to the internet (what it sends is the extension's own doing; Cutroom itself sends nothing)",
    "command_layer": "Add commands to Cutroom's command layer: Auto Edit can plan with them, the Self-Test runs "
                     "their examples",
    "asset_library": "Read and add to the asset library: pictures, icons, LUTs, sounds and video with their licences",
    "publishing": "Upload finished videos to the owner's accounts (sign-in through the platform's own page; nothing "
                  "is sent before Upload)",
    "skills": "Add skills to Auto Edit's planner, list them and remove the ones it added (a skill is text, example "
              "plans and preferences: no code, no permissions)",
}
V1_PERMISSIONS = ("commands", "read_project", "edit_project")
MAX_PACKAGE_BYTES = 20 * 1024 * 1024
MAX_FILES = 500
_ID = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}")
_KEY = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")  # Panel keys: part of a dock's object name and a command id.
_RULE = re.compile(r"\s*(>=|<=|==|>|<)\s*(\d+(?:\.\d+)*)\s*")
_PREFIX = re.compile(r"[a-z][a-z_]{0,31}")              # A command prefix (the manifest's command_prefix).
_COMMAND_ID = re.compile(r"[a-z][a-z_]*\.[a-z][a-z_]*")  # "<prefix>.<verb>", the catalog's rule for every command.
_PARAM = re.compile(r"[a-z][a-z0-9_]{0,63}")              # A command parameter's name.
_SECRET = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")  # A secret's name (api.secrets).
PARAM_KINDS = ("int", "float", "str", "bool", "list", "dict", "object", "any")
COMMAND_SPEC_KEYS = {"id", "title", "description", "use_when", "params", "result", "reversible", "destructive",
                     "goals", "handler", "example"}
# v2.2: the settings api.export understands (an export target's name, or the size, quality and format; the rest as
# in Export Media).
EXPORT_SETTING_KEYS = ("target", "width", "height", "quality", "codec", "fps", "fast", "range", "watermark",
                       "overwrite")


class ExtensionError(ValueError):
    """A problem with an extension package or call, safe to show the user."""


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    version: str
    api_version: int
    entry: str
    permissions: tuple[str, ...]
    author: str = ""
    description: str = ""
    cutroom_versions: str = ""  # v2: ">=0.5.0,<0.7"; empty means any version (v1 manifests).
    self_check: bool = False    # v2: the entry defines self_check(api) for the Self-Test.
    command_prefix: str = ""    # v2.1: the prefix of the extension's command-layer commands ("asset" for asset.*);
                                # empty means the extension id with every non-letter as "_".


@dataclass
class InstalledExtension:
    manifest: Manifest
    folder: Path
    enabled: bool
    error: str = ""
    commands: list = field(default_factory=list)
    panels: list = field(default_factory=list)  # (key, title, factory) added through api.add_panel
    version_error: str = ""                     # Set when cutroom_versions excludes this Cutroom: never activated.
    module: object = None                       # The loaded entry module while the extension is active.
    command_ids: list = field(default_factory=list)  # Command-layer ids registered through api.register_command.
    fixtures: list = field(default_factory=list)     # Fixture names registered through api.register_fixture.
    command_specs: dict = field(default_factory=dict)     # id -> the CommandSpec this record registered.
    fixture_factories: dict = field(default_factory=dict)  # name -> the factory this record registered.


# Which extension registered each command-layer command and fixture (by id), across managers: a second manager of
# the same extension (a window closed and another opened in one process, the Self-Test's host) replaces its own
# earlier registration; another extension is refused.
_COMMAND_OWNERS: dict[str, str] = {}
_FIXTURE_OWNERS: dict[str, str] = {}


def command_prefix_for(manifest: Manifest) -> str:
    """The prefix of the extension's command ids: the manifest's command_prefix, else its id with every non-letter
    as "_" ("asset-hub" -> "asset_hub")."""
    return manifest.command_prefix or re.sub(r"[^a-z]", "_", manifest.id)


def command_method(ident: str, command_id: str) -> str:
    """The Editor method an extension's command is installed as: ext_<extension id with non-letters as _>_<verb>,
    so every dispatch site's getattr(editor, spec.method) finds it like a core command's."""
    return f"ext_{re.sub(r'[^a-z]', '_', ident)}_{command_id.split('.', 1)[1]}"


# ----------------------------------------------------------------------------- version compatibility (v2)
def parse_version(text: str) -> tuple[int, ...]:
    """'0.5.0' -> (0, 5, 0). A suffix that is not a number ends the reading ('0.5.0-beta' is 0.5.0)."""
    parts = []
    for piece in str(text).split("."):
        digits = re.match(r"\d+", piece)
        if digits is None:
            break
        parts.append(int(digits.group()))
    return tuple(parts) or (0,)


def version_rules(spec: str) -> list[tuple[str, str]]:
    """The comparisons of a cutroom_versions text, syntax checked: '>=0.5.0,<0.7' -> [('>=', '0.5.0'), ('<', '0.7')]."""
    rules = []
    for part in str(spec).split(","):
        if not part.strip():
            continue
        match = _RULE.fullmatch(part)
        if match is None:
            raise ExtensionError(f"cutroom_versions must be comparisons such as '>=0.5.0,<0.7', not '{part.strip()}'.")
        rules.append((match.group(1), match.group(2)))
    return rules


def version_allowed(spec: str, app_version: str) -> bool:
    """Whether ``app_version`` satisfies every comparison of ``spec`` ('' allows every version)."""
    current = parse_version(app_version)
    for operator, wanted in version_rules(spec):
        other = parse_version(wanted)
        width = max(len(current), len(other))
        a, b = current + (0,) * (width - len(current)), other + (0,) * (width - len(other))
        if not {">=": a >= b, ">": a > b, "<=": a <= b, "<": a < b, "==": a == b}[operator]:
            return False
    return True


def version_words(spec: str) -> str:
    """The versions a spec allows, in words: '>=0.5.0,<0.7' -> '0.5.0 to 0.6.x', '>=0.5.0' -> '0.5.0 or newer',
    '<0.7' -> 'up to 0.6.x', '==0.5.0' -> '0.5.0 exactly'; anything else is shown as written."""
    rules = version_rules(spec)
    bounds = dict(rules)
    if len(rules) == 1 and "==" in bounds:
        return f"{bounds['==']} exactly"
    if len(rules) != len(bounds) or "==" in bounds:
        return spec.strip()

    def before(text: str) -> str:
        parts = list(parse_version(text))
        while len(parts) > 1 and parts[-1] == 0:
            parts.pop()
        if parts[-1] == 0:
            return f"before {text}"
        parts[-1] -= 1
        return ".".join(map(str, parts)) + (".x" if len(parts) < 3 else "")

    low = bounds.get(">=") or (f"after {bounds['>']}" if ">" in bounds else "")
    high = bounds.get("<=") or (before(bounds["<"]) if "<" in bounds else "")
    if low and high:
        return f"{low} to {high}"
    if low:
        return f"{low} or newer"
    if high:
        return f"up to {high}"
    return spec.strip() or "any version"


def version_problem(manifest: Manifest, app_version: str | None = None) -> str:
    """'' when the extension supports this Cutroom; otherwise the reason, naming the needed range and this version."""
    if not manifest.cutroom_versions:
        return ""
    if app_version is None:
        from version import APP_VERSION
        app_version = APP_VERSION
    if version_allowed(manifest.cutroom_versions, app_version):
        return ""
    return (f"{manifest.name} {manifest.version} needs Cutroom {version_words(manifest.cutroom_versions)}, "
            f"this is {app_version}.")


def permission_lines(permissions) -> list[str]:
    """One line per declared permission for the install dialog and Manage Extensions: 'name: what it allows'."""
    return [f"{name}: {PERMISSIONS.get(name, 'unknown permission')}" for name in permissions]


# ----------------------------------------------------------------------------- v2.2: the hosts' answers (step 13)
# One rule for every host (the window, the Self-Test's, the tests'), so api.markers & co. read a project the same way
# everywhere.
def project_markers(project) -> list[dict]:
    """The sequence's markers by time: [{"position_ms", "name", "color", "duration_ms", "comment"}] (api.markers;
    the last three since UI_GAP row 25 - 0 ms is a point marker)."""
    return [{"position_ms": int(marker.position_ms), "name": str(marker.name),
             "color": str(getattr(marker, "color", "purple")), "duration_ms": int(getattr(marker, "duration_ms", 0)),
             "comment": str(getattr(marker, "comment", ""))}
            for marker in sorted(project.markers, key=lambda marker: (marker.position_ms, marker.name))]


def sequence_shape(project) -> dict:
    """The sequence's name, size, rate, length and In / Out window (api.sequence); ``out_ms`` is the length when no
    Out point is set, so in_ms..out_ms is always what an export of the range "in-out" covers."""
    duration = int(project.duration_ms)
    out = project.timeline_out_ms
    return {"name": str(project.sequence_name or project.name), "width": int(project.width),
            "height": int(project.height), "fps": round(float(project.frame_rate), 3), "duration_ms": duration,
            "in_ms": int(project.timeline_in_ms or 0), "out_ms": duration if out is None else int(out)}


def transcript_text(project, max_chars: int = 6000) -> str:
    """The words of the timeline's clips on timeline time, one "[start-end] text" line per cue, at most ``max_chars``
    (auto_plan.timeline_transcript, the transcript Auto Edit's plans read)."""
    from auto_plan import timeline_transcript
    return timeline_transcript(project, max_chars=max_chars)[0]


def caption_texts(project) -> list[dict]:
    """The text clips of the caption tracks (tracks named "Captions..."), by time: [{"start_ms", "end_ms", "text"}]
    (subtitles.caption_track_cues, what Export Captions writes)."""
    from subtitles import caption_track_cues
    return [{"start_ms": int(start), "end_ms": int(end), "text": text}
            for start, end, text in caption_track_cues(project)]


def spelling_flags(texts, memories) -> list[dict]:
    """The remembered misspellings in ``texts``: one {"text", "wrong", "right"} per text and misspelling found, in the
    order of the texts and of the words in each - "wrong" as the text writes it, "right" as the owner taught Vidu.
    ``memories`` are Vidu's spelling memories (MemoryStore.spellings); the matching is Vidu's own (whole words, any
    case, the longest phrase first: "Mohammad Ali Jinah" is one flag, not also one for "Jinah"), so a flag is exactly
    what Vidu's spelling would change."""
    from vidu_memory import _pattern, _wrong_phrases
    pairs = _wrong_phrases(memories or [])
    flags = []
    for text in texts:
        found = []  # (start, end, wrong as written, right)
        for memory, wrong in pairs:
            right = str(memory.data.get("right", "")).strip()
            if not right:
                continue
            for match in _pattern(wrong).finditer(text):
                start, end = match.span()
                if match.group(0) == right or any(start < other_end and other_start < end
                                                  for other_start, other_end, _wrong, _right in found):
                    continue
                found.append((start, end, match.group(0), right))
        for _start, _end, wrong, right in sorted(found):
            flag = {"text": text, "wrong": wrong, "right": right}
            if flag not in flags:
                flags.append(flag)
    return flags


# ----------------------------------------------------------------------------- v2.3: vision (step 14)
THUMBNAIL_COUNT = 24  # api.thumbnail_scores asks for 1 to this many frames.


def thumbnail_scores(project, store, count: int = 6, cancel=None) -> list[dict]:
    """The project's best thumbnail frames, best first, as api.thumbnail_scores gives them: [{"ms", "score",
    "why"}] - vision.thumbnail_scores with ``store`` (a vision.VisionStore, or a data folder to make one on), the
    frames of the topmost picture at the sample points scored on sharpness, exposure, a face of a good size near a
    third line and no motion blur. Every host answers with this, so the window, the Self-Test and the tests agree."""
    import vision
    if not isinstance(store, vision.VisionStore):
        store = vision.VisionStore(store)
    return [{"ms": int(item["ms"]), "score": float(item["score"]), "why": str(item["why"])}
            for item in vision.thumbnail_scores(project, store, count, cancel=cancel)]


# ----------------------------------------------------------------------------- v2.4: skills (step 15)
SKILL_FIELDS = ("id", "name", "description", "goals", "languages", "version", "author", "enabled", "first_party")


def skill_row(skill) -> dict:
    """One installed skill (a skills.Skill) as the Skills panel and api.skills.list give it: {"id", "name",
    "description", "goals", "languages", "version", "author", "enabled", "first_party"} in plain text, lists and
    booleans."""
    summary = skill.summary()
    row = {key: summary.get(key) for key in SKILL_FIELDS}
    row["goals"], row["languages"] = list(row["goals"] or ()), list(row["languages"] or ())
    row["enabled"], row["first_party"] = bool(row["enabled"]), bool(row["first_party"])
    return row


def skill_rows(store) -> list[dict]:
    """Every skill of a skills.SkillStore as skill_row gives it: Cutroom's own first, then by name. Every host lists
    the library with this, so the Skills panel, api.skills.list and the Self-Test agree."""
    rows = [skill_row(skill) for skill in store.list()]
    return sorted(rows, key=lambda row: (not row["first_party"], row["name"].casefold(), row["id"]))


def skill_package_id(path) -> str:
    """The id a skill folder or .zip declares in its skill.json (at the top, or inside the .zip's one wrapping
    folder) without installing it; "" when it cannot be read - the store's install then says what is wrong."""
    import skills
    path = Path(path)
    try:
        if path.is_dir():
            data = json.loads((path / skills.MANIFEST).read_text(encoding="utf-8"))
        else:
            with zipfile.ZipFile(path) as archive:
                names = [name for name in archive.namelist() if PurePosixPath(name).name == skills.MANIFEST
                         and len(PurePosixPath(name).parts) <= 2]
                name = skills.MANIFEST if skills.MANIFEST in names else (names[0] if len(names) == 1 else "")
                if not name:
                    return ""
                with archive.open(name) as stream:
                    data = json.loads(stream.read(skills.MAX_FILE_BYTES).decode("utf-8"))
    except (OSError, ValueError, zipfile.BadZipFile, KeyError):
        return ""
    ident = data.get("id") if isinstance(data, dict) else None
    return ident if isinstance(ident, str) else ""


def read_manifest(folder: Path) -> Manifest:
    path = Path(folder) / MANIFEST
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ExtensionError(f"{MANIFEST} is missing or not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise ExtensionError(f"{MANIFEST} must be a JSON object.")
    ident = data.get("id")
    if not isinstance(ident, str) or not _ID.fullmatch(ident):
        raise ExtensionError("The extension id must be 2-64 lowercase letters, digits, '.', '_' or '-'.")
    for key in ("name", "version"):
        if not isinstance(data.get(key), str) or not data[key].strip() or len(data[key]) > 128:
            raise ExtensionError(f"The extension {key} must be short nonempty text.")
    api_version = data.get("api_version")
    if api_version not in SUPPORTED_API_VERSIONS or isinstance(api_version, bool):
        raise ExtensionError(f"This extension needs API version {api_version}; Cutroom Local provides "
                             f"{' and '.join(map(str, SUPPORTED_API_VERSIONS))}.")
    entry = data.get("entry", "main.py")
    pure = PurePosixPath(entry) if isinstance(entry, str) else None
    if (pure is None or pure.is_absolute() or ".." in pure.parts or pure.suffix != ".py"
            or not (Path(folder) / entry).is_file()):
        raise ExtensionError("The entry must be an existing .py file inside the extension folder.")
    permissions = data.get("permissions", [])
    # A v1 manifest keeps v1's surface: the permissions of version 2 need api_version 2 (and so a version range).
    allowed = PERMISSIONS if api_version >= 2 else dict.fromkeys(V1_PERMISSIONS)
    if not isinstance(permissions, list) or any(p not in allowed for p in permissions):
        raise ExtensionError(f"Unknown permission for API version {api_version}. Allowed: {', '.join(allowed)}.")
    texts = {key: data.get(key, "") for key in ("author", "description")}
    if any(not isinstance(value, str) or len(value) > 2000 for value in texts.values()):
        raise ExtensionError("Author/description must be text (at most 2000 characters).")
    versions = data.get("cutroom_versions", "")
    if api_version >= 2:
        # The owner: "The extension declares the Cutroom versions it supports." A v2 manifest must say which.
        if not isinstance(versions, str) or not versions.strip() or len(versions) > 200:
            raise ExtensionError("A version 2 manifest must declare cutroom_versions, for example \">=0.5.0,<0.7\".")
        version_rules(versions)  # Syntax checked here, so a bad spec is refused at install, not at start-up.
    elif versions:
        raise ExtensionError("cutroom_versions needs api_version 2.")
    self_check = data.get("self_check", False)
    if not isinstance(self_check, bool):
        raise ExtensionError("self_check must be true or false.")
    prefix = data.get("command_prefix", "")
    if not isinstance(prefix, str) or (prefix and not _PREFIX.fullmatch(prefix)):
        raise ExtensionError("command_prefix must be 1 to 32 lowercase letters or '_', for example \"asset\".")
    if prefix and api_version < 2:
        raise ExtensionError("command_prefix needs api_version 2.")
    return Manifest(ident, data["name"].strip(), data["version"].strip(), api_version, entry,
                    tuple(dict.fromkeys(permissions)), texts["author"], texts["description"],
                    versions.strip() if api_version >= 2 else "", self_check, prefix)


def _package_size(folder: Path) -> tuple[int, int]:
    total = count = 0
    for path in Path(folder).rglob("*"):
        if path.is_symlink():
            raise ExtensionError("Extension packages may not contain links.")
        if path.is_file():
            total += path.stat().st_size
            count += 1
    return total, count


class ExtensionSettings:
    """An extension's own settings (``api.settings``): ``get`` / ``set`` of JSON values, kept in one file in the
    extension's data folder and written atomically, so a crash never leaves half a file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._values: dict | None = None

    def _load(self) -> dict:
        if self._values is None:
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                self._values = data if isinstance(data, dict) else {}
            except (OSError, ValueError):
                self._values = {}
        return self._values

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text(json.dumps(self._values, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, self.path)

    def get(self, key: str, default=None):
        return self._load().get(key, default)

    def set(self, key: str, value) -> None:
        if not isinstance(key, str) or not key:
            raise ExtensionError("A settings key must be text.")
        try:
            json.dumps(value)
        except (TypeError, ValueError) as error:
            raise ExtensionError(f"A settings value must be JSON data (text, numbers, lists, dicts): {error}") from error
        self._load()[key] = value
        self._save()

    def remove(self, key: str) -> None:
        if self._load().pop(key, None) is not None:
            self._save()

    def as_dict(self) -> dict:
        return dict(self._load())

    def keys(self):
        return list(self._load())

    def __getitem__(self, key):
        return self._load()[key]

    def __setitem__(self, key, value):
        self.set(key, value)

    def __contains__(self, key):
        return key in self._load()

    def __len__(self):
        return len(self._load())


class _LocalProvider:
    """Cutroom's local model as an extension sees it: the server starts when the first completion asks for it (the
    way Auto Edit starts it inside its worker), so a call from a panel never holds the UI thread for the start."""

    def __init__(self, provider):
        self._provider = provider

    def __getattr__(self, name):
        return getattr(self._provider, name)

    def complete_json(self, system, prompt, schema, **options):
        import ai_local
        if ai_local.installed() is None:
            raise ExtensionError("No local model is installed yet: Auto Edit > Set Up Local AI installs one.")
        ai_local.SERVER.ensure()
        return self._provider.complete_json(system, prompt, schema, **options)


class _Templates:
    """``api.templates``: the core template library (template_format.py, docs/TEMPLATE_FORMAT_V2.md). The module
    is imported when a call needs it: the editor runs without it, and so does this manager."""

    def __init__(self, api: "ExtensionAPI"):
        self._api = api

    def _module(self):
        self._api._require("templates")
        try:
            import template_format
        except ImportError as error:
            raise ExtensionError("The template library is not part of this Cutroom.") from error
        return template_format

    def _store(self):
        self._module()
        store = getattr(self._api._manager.host, "template_store", None)
        if store is None:
            from project import Editor
            store = getattr(Editor, "template_store", None)
        if store is None:
            raise ExtensionError("The template library is not open in this Cutroom.")
        return store

    @staticmethod
    def _call(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ExtensionError:
            raise
        except (ValueError, KeyError, OSError) as error:
            raise ExtensionError(str(error) or type(error).__name__) from error

    def validate(self, template: dict) -> list[str]:
        """Every problem of a template, one per entry; [] when it is valid (template_format.problems)."""
        return list(self._call(self._module().problems, template))

    def save(self, template: dict, assets=None, fonts=None, preview=None) -> str:
        """Into the library: validated, files copied in, the id returned."""
        return self._call(self._store().save, template, assets=assets, fonts=fonts, preview=preview)

    def list(self) -> list:
        return self._call(self._store().list)

    def get(self, template_id: str) -> dict:
        return self._call(self._store().get, template_id)

    def delete(self, template_id: str) -> None:
        self._call(self._store().delete, template_id)

    def instantiate(self, template_or_id, values: dict | None = None, aspect: str = "") -> dict:
        """The instance's inner project (a plain dict) for previews."""
        module = self._module()
        template = self.get(template_or_id) if isinstance(template_or_id, str) else template_or_id
        return self._call(module.instantiate, template, dict(values or {}), aspect=aspect)

    def format_spec(self) -> str:
        return self._module().FORMAT_SPEC

    def examples(self) -> list:
        import copy
        return copy.deepcopy(list(self._module().EXAMPLES))


class _Providers:
    """``api.providers``: the app's model providers and its stored keys (ai_providers.AISettings), a choice per task
    (the extension's own task key keeps its own choice), consent for a paid provider asked once through the app."""

    def __init__(self, api: "ExtensionAPI"):
        self._api = api

    def _settings(self):
        self._api._require("model_providers")
        settings = getattr(getattr(self._api._manager.host, "auto_edit", None), "settings", None)
        if settings is None:
            raise ExtensionError("This Cutroom host has no model settings.")
        return settings

    @staticmethod
    def _task(task) -> str:
        if not isinstance(task, str) or not task.strip() or len(task) > 64:
            raise ExtensionError("A task key is short text, for example 'plan' or the extension's id.")
        return task.strip()

    def list(self) -> list[dict]:
        settings = self._settings()
        from ai_providers import PROVIDERS
        return [{"id": info.id, "title": info.title, "leaves_pc": info.leaves_pc,
                 "configured": not info.needs_key or bool(settings.key(info.id))} for info in PROVIDERS.values()]

    def choice(self, task: str = "plan") -> dict:
        """{"provider", "model", "endpoint"} for a task; 'plan' is the app's own choice."""
        return dict(self._settings().choice(self._task(task)))

    def choose(self, task: str, provider_id: str, model: str = "", endpoint: str = "") -> None:
        settings = self._settings()
        try:
            settings.choose(self._task(task), str(provider_id), str(model or ""), str(endpoint or ""))
        except (ValueError, RuntimeError, OSError) as error:  # ProviderError is a RuntimeError.
            raise ExtensionError(str(error)) from error

    def make(self, task: str = "plan"):
        """A Provider with ``complete_json(system, prompt, schema)`` for the task's choice. A paid provider asks the
        owner's consent once, through the app (declined: ExtensionError, nothing sent), and is held to the open
        video's budget (the host's budget_guard: every request estimated and checked first; a host without one
        refuses paid use - nothing sent). The local model's server starts with the first completion."""
        settings = self._settings()
        choice = settings.choice(self._task(task))
        from ai_providers import PROVIDERS, ProviderError
        info = PROVIDERS[choice["provider"]]
        if info.leaves_pc:
            consent = self._api._host("provider_consent")
            # A vision provider is given pictures: its own notice ("frames"), asked once like the text's.
            allowed = consent(info.id, "frames") if task == "vision" else consent(info.id)
            if not allowed:
                what = "frames" if task == "vision" else "text"
                raise ExtensionError(f"You did not allow sending {what} to {info.title}; nothing was sent.")
        try:
            provider = settings.provider(task)
        except (ProviderError, ValueError, OSError) as error:
            raise ExtensionError(str(error)) from error
        if info.leaves_pc:
            # The owner's rule: paid AI only within the video's budget, never a silent spend (architecture audit,
            # 17 Nov 2026: make() asked consent but had no budget guard - Template Studio, Asset Hub, Publishing).
            try:
                guard = getattr(self._api._manager.host, "budget_guard", None)
                if guard is None:
                    raise ExtensionError(f"This Cutroom cannot hold {info.title} to a video's budget here; "
                                         "nothing was sent.")
                return guard(provider, info.id, choice.get("model", ""), task)
            except ExtensionError:
                raise
            except (ValueError, RuntimeError, OSError) as error:
                raise ExtensionError(str(error)) from error
        return _LocalProvider(provider) if info.id == "local" else provider

    def spend(self, provider_id: str, model: str, *, unit: str, amount: float = 1.0, task: str = "generate"):
        """Before unit-priced paid work an extension sends itself (a generated picture): the owner's consent (asked
        once), then the open video's budget checked with the work's price (ai_budget.estimate_units). Refused
        (consent declined, a Local video, over the budget, a host without budgets): ExtensionError, and the
        extension must send nothing. Returns done(): call it after the work succeeded, to count its cost."""
        self._settings()
        from ai_providers import PROVIDERS
        info = PROVIDERS.get(str(provider_id))
        if info is None:
            raise ExtensionError(f"No model provider called '{provider_id}'.")
        task = self._task(task)
        if not info.leaves_pc:
            return lambda: 0.0  # Work on this PC costs nothing.
        if not self._api._host("provider_consent")(info.id):
            raise ExtensionError(f"You did not allow sending text to {info.title}; nothing was sent.")
        service = getattr(self._api._manager.host, "budget_units", None)
        if service is None:
            raise ExtensionError(f"This Cutroom cannot hold {info.title} to a video's budget here; nothing was sent.")
        try:
            return service(info.id, str(model or ""), str(unit), float(amount), task)
        except (ValueError, RuntimeError, OSError) as error:
            raise ExtensionError(str(error)) from error

    def for_video(self, task: str = "plan") -> dict:
        """v2.5 (the owner's decisions X7 / R18: no silent paid use): the task's provider for the OPEN video's
        Local / Paid / Mixed mode, as Auto Edit routes its own tasks (AISettings.routed_choice; the mode is asked
        once per video when it was never chosen), a paid one asked for consent once and held to the video's budget
        (ai_budget.GuardedProvider: it stops and asks before a request that could pass it). Call it on the window's
        thread (it may ask a question); use the provider in a job. {"provider", "choice", "mode", "leaves_pc",
        "title"}; a refusal (the mode question cancelled, consent declined, no paid AI connected) is an
        ExtensionError whose sentence says that nothing was sent."""
        self._settings()
        task = self._task(task)
        try:
            made = self._api._host("video_provider")(task)
        except ExtensionError:
            raise
        except (ValueError, RuntimeError, OSError) as error:  # ProviderError is a RuntimeError.
            raise ExtensionError(str(error)) from error
        from ai_providers import PROVIDERS
        choice = dict(made["choice"])
        info = PROVIDERS[choice["provider"]]
        provider = made["provider"]
        return {"provider": _LocalProvider(provider) if info.id == "local" else provider, "choice": choice,
                "mode": str(made["mode"]), "leaves_pc": bool(info.leaves_pc), "title": info.title}


class _Render:
    """``api.render``: Cutroom's own renderer on a scratch copy of a project."""

    def __init__(self, api: "ExtensionAPI"):
        self._api = api

    def frame(self, project_dict, at_ms: int, out_png, height: int | None = 270) -> Path:
        """One paused frame of the project (a dict as Project.to_dict gives it, or a Project) as a PNG."""
        self._api._require("render")
        from project import Project, clone_data
        import media_engine
        try:
            project = Project.from_dict(project_dict) if isinstance(project_dict, dict) else clone_data(project_dict)
            if not isinstance(project, Project):
                raise ValueError("render.frame needs a project dict.")
            return media_engine.render_frame(project, int(at_ms), Path(out_png),
                                             height=int(height) if height else None, overwrite=True)
        except (ValueError, OSError, RuntimeError, TypeError) as error:  # MediaError is a RuntimeError.
            raise ExtensionError(str(error) or type(error).__name__) from error


class _AssetLibrary:
    """``api.asset_library`` (v2.1): the core asset library of the data folder (asset_library.AssetLibrary) through
    the host's ``asset_library()`` service; every refusal of the library is an ExtensionError with its words."""

    def __init__(self, api: "ExtensionAPI"):
        self._api = api

    def _library(self):
        self._api._require("asset_library")
        library = self._api._host("asset_library")()
        if library is None:
            raise ExtensionError("This Cutroom host has no asset library.")
        return library

    @staticmethod
    def _call(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ExtensionError:
            raise
        except (ValueError, OSError, TypeError) as error:
            raise ExtensionError(str(error) or type(error).__name__) from error

    @staticmethod
    def _kinds(kinds):
        import asset_library
        if kinds is None:
            return None
        if isinstance(kinds, str):
            kinds = [kinds]
        try:
            kinds = [str(kind) for kind in kinds]
        except TypeError as error:
            raise ExtensionError("kinds is a list of asset kinds.") from error
        unknown = [kind for kind in kinds if kind not in asset_library.KINDS]
        if unknown:
            raise ExtensionError(f"Unknown asset kind(s) {', '.join(unknown)}; the kinds are "
                                 f"{', '.join(asset_library.KINDS)}.")
        return kinds

    def search(self, query: str = "", kinds=None) -> list:
        """The library entries matching every word of the query (name, kind, tags, provenance), as the library's
        own search gives them: {"type", "kind", "id", "name", "detail", "missing"}; ``kinds`` narrows to those."""
        return self._call(self._library().search, str(query or ""), kinds=self._kinds(kinds))

    def add(self, path, kind: str, name: str = "", tags=(), provenance=None) -> dict:
        """Copy a file into the library as a ``kind`` asset (lut, image, icon, video, audio) with its provenance
        (source, author, license, url, credit, licence_url, source_id, use); the new record."""
        import asset_library
        try:
            path = os.fspath(path)
        except TypeError as error:
            raise ExtensionError("add needs a file path.") from error
        if kind not in asset_library.KINDS:
            raise ExtensionError(f"Unknown asset kind {kind!r}; the kinds are {', '.join(asset_library.KINDS)}.")
        if provenance is not None and not isinstance(provenance, dict):
            raise ExtensionError("provenance is a dict of the provenance fields: "
                                 f"{', '.join(asset_library.PROVENANCE_FIELDS)}.")
        if not isinstance(name, str) or not isinstance(tags, (list, tuple)):
            raise ExtensionError("add takes a text name and a list of text tags.")
        return self._call(self._library().import_file, path, kind, name=name.strip() or None,
                          tags=[str(tag) for tag in tags], provenance=provenance)

    def get(self, asset_id: str) -> dict:
        """The record of one asset; ExtensionError when the library does not hold it."""
        return self._call(self._library().get, str(asset_id))

    def path(self, asset_id: str) -> Path:
        """Where the library keeps the asset's copy."""
        library = self._library()
        return Path(library.path(self._call(library.get, str(asset_id))))

    def derive_image(self, asset_id: str, crop=None, size=None, name=None) -> dict:
        """A new image asset cut (``crop`` = (x, y, width, height)) and / or scaled (``size`` = (width, height))
        from an image asset; the original stays."""
        return self._call(self._library().derive_image, str(asset_id), crop=crop, size=size, name=name)

    def recolor_icon(self, asset_id: str, color: str, size: int, name=None) -> dict:
        """A new PNG image asset: the SVG icon in one #RRGGBB colour at ``size`` pixels wide."""
        return self._call(self._library().recolor_icon, str(asset_id), color, size, name=name)

    def recolor_image(self, asset_id: str, color: str, name=None) -> dict:
        """A new PNG image asset: the raster picture in one #RRGGBB colour (its brightness and transparency kept)."""
        return self._call(self._library().recolor_image, str(asset_id), color, name=name)

    def remove(self, asset_id: str) -> None:
        """Remove the library's copy and its record (a project that uses the file keeps its path)."""
        self._call(self._library().remove, str(asset_id))


class _Secrets:
    """``api.secrets`` (v2.1): keys for the extension's own services, protected with Windows DPAPI like the app's
    provider keys (ai_providers._dpapi) and kept in <data_dir>/secrets.json, which goes with the extension's data."""

    def __init__(self, api: "ExtensionAPI"):
        self._api = api

    def _path(self) -> Path:
        return self._api.data_dir / "secrets.json"

    @staticmethod
    def _checked(name) -> str:
        if not isinstance(name, str) or not _SECRET.fullmatch(name):
            raise ExtensionError("A secret's name is a short identifier (letters, digits, '_', '-', '.'; up to 64 "
                                 "characters), for example 'pexels_key'.")
        return name

    def _read(self) -> dict:
        try:
            data = json.loads(self._path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data: dict) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(temporary, path)

    def names(self) -> list[str]:
        """The names with a stored value (never the values), for a Keys... dialog."""
        self._api._require("network")
        return sorted(self._read())

    def get(self, name: str) -> str:
        """The stored value, or "" when none is stored. A value this Windows account cannot unprotect (another
        account stored it) is an ExtensionError with the reason."""
        self._api._require("network")
        stored = self._read().get(self._checked(name))
        if not stored:
            return ""
        from ai_providers import ProviderError, _dpapi
        try:
            return _dpapi(base64.b64decode(stored), protect=False).decode("utf-8")
        except (ProviderError, ValueError, OSError) as error:
            raise ExtensionError(f"The stored secret '{name}' could not be read on this PC: {error}") from error

    def set(self, name: str, value: str) -> None:
        """Store a value DPAPI-protected; "" removes it. On a PC where DPAPI fails nothing is stored and the
        ExtensionError says why."""
        self._api._require("network")
        name = self._checked(name)
        if not isinstance(value, str):
            raise ExtensionError("A secret's value is text; '' removes it.")
        data = self._read()
        if value.strip():
            from ai_providers import ProviderError, _dpapi
            try:
                data[name] = base64.b64encode(_dpapi(value.strip().encode("utf-8"), protect=True)).decode("ascii")
            except (ProviderError, OSError) as error:
                raise ExtensionError(f"The secret '{name}' could not be protected on this PC: {error}") from error
        else:
            data.pop(name, None)
        self._write(data)


class _Skills:
    """``api.skills`` (v2.4, step 15; docs/PHASE_C_SKILLS.md section 1): the owner's skill library
    (skills.SkillStore) through the host's ``skill_store()`` service. The store's own checks hold for an extension as
    for the owner's Install...: no code, no file over 2 MB, every required and example command registered, no
    permission granted. An extension replaces and removes only what it installed itself and nobody changed since:
    its data folder keeps each such skill's id with the hash of its files (skills.json), so a skill the owner edited,
    or removed and installed again, is the owner's. The owner's skills and Cutroom's own are the owner's to remove,
    in the Skills panel. After a change the host's ``skills_changed()`` (when it has one) shows the library again."""

    OWNED = "skills.json"

    def __init__(self, api: "ExtensionAPI"):
        self._api = api

    def _store(self):
        self._api._require("skills")
        store = self._api._host("skill_store")()
        if store is None:
            raise ExtensionError("This Cutroom host has no skill library.")
        return store

    @staticmethod
    def _call(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except ExtensionError:
            raise
        except (ValueError, KeyError, OSError) as error:  # SkillError is a ValueError.
            raise ExtensionError(str(error).strip("'\"") or type(error).__name__) from error

    def _owned_path(self) -> Path:
        return self._api.data_dir / self.OWNED

    def _recorded(self) -> dict[str, str]:
        try:
            data = json.loads(self._owned_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        installed = data.get("installed", {}) if isinstance(data, dict) else {}
        if not isinstance(installed, dict):
            return {}
        return {str(ident): str(digest) for ident, digest in installed.items() if isinstance(digest, str)}

    def _record(self, recorded: dict[str, str]) -> None:
        path = self._owned_path()
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps({"installed": dict(sorted(recorded.items()))}, indent=1), encoding="utf-8")
        os.replace(temporary, path)

    @staticmethod
    def _folder(store, skill_id: str) -> Path | None:
        """The skill's folder in the store, or None for a text that is no skill id (the store's checks say so)."""
        try:
            return store.folder(skill_id)
        except ValueError:
            return None

    def _owned(self, store) -> set[str]:
        """The ids of the installed skills this extension installed and nobody changed since (their files hash as
        they did after the install)."""
        import skills
        owned = set()
        for ident, digest in self._recorded().items():
            folder = self._folder(store, ident)
            try:
                if folder is not None and folder.is_dir() and skills._digest(folder) == digest:
                    owned.add(ident)
            except OSError:
                continue
        return owned

    def _changed(self) -> None:
        service = getattr(self._api._manager.host, "skills_changed", None)
        if callable(service):
            try:
                service()
            except Exception:  # noqa: BLE001 - the library changed; a panel that cannot show it is the host's own
                logging.getLogger("cutroom").exception("The host could not show the changed skill library.")

    def list(self) -> list[dict]:
        """Every installed skill, Cutroom's own first: [{"id", "name", "description", "goals", "languages",
        "version", "author", "enabled", "first_party", "mine"}]; "mine" is true for the skills this extension
        installed and nobody changed since (the ones its install may replace and its remove may take away)."""
        store = self._store()
        rows = self._call(skill_rows, store)
        owned = self._owned(store)
        return [{**row, "mine": row["id"] in owned} for row in rows]

    def install(self, folder) -> dict:
        """Install a skill folder (or a .zip of one) into the owner's library, on, as Install... in the Skills panel
        does; the installed skill as list() gives it. A skill with the id of one installed already is refused -
        unless this extension installed that one and nobody changed it since: then it is replaced, its on / off
        choice kept. Everything the store's checks refuse is refused with their words."""
        import skills
        store = self._store()
        try:
            source = Path(os.fspath(folder))
        except TypeError as error:
            raise ExtensionError("install needs the path of a skill folder or a .zip of one.") from error
        if not (source.is_dir() or (source.is_file() and source.suffix.lower() == ".zip")):
            raise ExtensionError(f"install: there is no skill folder or .zip at {source}.")
        ident = skill_package_id(source)
        target = self._folder(store, ident) if ident else None
        present = target is not None and target.exists()
        if present and ident not in self._owned(store):
            raise ExtensionError(f"A skill with the id '{ident}' is installed already (the owner's or Cutroom's own, "
                                 "or one the owner changed); an extension cannot replace it.")
        enable = True
        if present:
            enable = next((row["enabled"] for row in self._call(skill_rows, store) if row["id"] == ident), True)
        skill = self._call(store.install, source, enable=enable, replace=present)
        recorded = self._recorded()
        recorded[skill.id] = skills._digest(skill.folder)
        self._record(recorded)
        self._changed()
        row = next((row for row in self._call(skill_rows, store) if row["id"] == skill.id), skill_row(skill))
        return {**row, "mine": True}

    def remove(self, skill_id: str) -> None:
        """Remove a skill this extension installed (and nobody changed since). Any other is refused: the owner
        removes it in the Skills panel."""
        store = self._store()
        if not isinstance(skill_id, str) or not skill_id:
            raise ExtensionError("remove needs a skill id (text), as list() gives it.")
        if skill_id not in self._owned(store):
            raise ExtensionError(f"{self._api._record.manifest.name} did not install the skill '{skill_id}' (or the "
                                 "owner changed it since); the owner removes it in the Skills panel.")
        self._call(store.remove, skill_id)
        recorded = self._recorded()
        recorded.pop(skill_id, None)
        self._record(recorded)
        self._changed()


class ExtensionAPI:
    """The versioned surface given to ``activate(api)``: the v1 calls, and the v2 ones for a v2 manifest."""

    api_version = API_VERSION

    def __init__(self, manager: "ExtensionManager", record: InstalledExtension):
        self._manager = manager
        self._record = record
        self.api_version = record.manifest.api_version  # What the manifest asked for: a v1 extension sees 1.
        self.templates = _Templates(self)
        self.providers = _Providers(self)
        self.render = _Render(self)
        self.asset_library = _AssetLibrary(self)
        self.secrets = _Secrets(self)
        self.skills = _Skills(self)
        self._settings: ExtensionSettings | None = None

    def _require(self, permission):
        if permission not in self._record.manifest.permissions:
            raise ExtensionError(f"{self._record.manifest.name} did not declare the '{permission}' permission.")

    def _host(self, name: str):
        """A host service, or a clear refusal when this host (a test's, a headless one) does not provide it."""
        service = getattr(self._manager.host, name, None)
        if service is None:
            raise ExtensionError(f"This Cutroom host does not provide '{name}'.")
        return service

    @property
    def ident(self) -> str:
        return self._record.manifest.id

    # -- v1 ---------------------------------------------------------------
    def add_command(self, title: str, callback, shortcut: str | None = None) -> None:
        """Add a command to the Extensions menu."""
        self._require("commands")
        if not isinstance(title, str) or not title.strip() or len(title) > 80 or not callable(callback):
            raise ExtensionError("A command needs a short title and a callable.")
        self._record.commands.append((title.strip(), callback, shortcut))

    def project_snapshot(self):
        """A private copy of the open project; changing it changes nothing."""
        self._require("read_project")
        return self._manager.host.project_copy()

    def edit(self, operation) -> bool:
        """Run ``operation(editor)`` as ONE undoable change on the open project."""
        self._require("edit_project")
        return self._manager.host.apply_edit(operation)

    def show_status(self, message: str) -> None:
        self._manager.host.show_status(f"{self._record.manifest.name}: {str(message)[:300]}")

    @property
    def log(self):
        return logging.getLogger(f"cutroom.extension.{self._record.manifest.id}")

    # -- v2: commands -----------------------------------------------------
    def run_command(self, command_id: str, args: dict | None = None):
        """One registered command through the command layer: validated, logged with source extension:<id>, one
        undo step. A refusal is an ExtensionError with the command's own words."""
        self._require("edit_project")
        if not isinstance(command_id, str) or not (args is None or isinstance(args, dict)):
            raise ExtensionError("run_command needs a command id and a dict of arguments.")
        try:
            return self._host("run_command")(self.ident, command_id, dict(args or {}))
        except ExtensionError:
            raise
        except (ValueError, OSError) as error:  # CommandError and every refusal are ValueErrors.
            raise ExtensionError(str(error) or type(error).__name__) from error

    def dry_run(self, command_id: str, args: dict | None = None) -> dict:
        """What the command would change, on a private copy (command_layer.dry_run)."""
        self._require("read_project")
        if not isinstance(command_id, str) or not (args is None or isinstance(args, dict)):
            raise ExtensionError("dry_run needs a command id and a dict of arguments.")
        import command_layer
        editor = getattr(self._manager.host, "editor", None)
        if editor is None:
            raise ExtensionError("This Cutroom host has no open project.")
        try:
            return command_layer.dry_run(editor, command_id, dict(args or {}))
        except (ValueError, OSError) as error:
            raise ExtensionError(str(error) or type(error).__name__) from error

    # -- v2.1: the extension's own commands (step 12) ----------------------
    @staticmethod
    def _command_params(command_id: str, entries) -> tuple:
        """The spec's params (dicts: name, type, required, description, default, choices, minimum, maximum) as
        command_layer.Param, each checked so a typo is refused at registration, not in a plan."""
        import command_layer
        if not isinstance(entries, (list, tuple)):
            raise ExtensionError(f"{command_id}: 'params' is a list of dicts (name, type, required, description, "
                                 "default, choices).")
        params, seen = [], set()
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else None
            if not isinstance(name, str) or not _PARAM.fullmatch(name):
                raise ExtensionError(f"{command_id}: each parameter is a dict with a 'name' of lowercase letters, "
                                     "digits and '_'.")
            if name in seen:
                raise ExtensionError(f"{command_id}: the parameter '{name}' is listed twice.")
            seen.add(name)
            unknown = sorted(set(entry) - {"name", "type", "required", "description", "default", "choices", "minimum",
                                           "maximum"})
            if unknown:
                raise ExtensionError(f"{command_id}: the parameter '{name}' has unknown field(s) {', '.join(unknown)}.")
            kind = entry.get("type", "any")
            if kind not in PARAM_KINDS:
                raise ExtensionError(f"{command_id}: the parameter '{name}' has the type {kind!r}; the types are "
                                     f"{', '.join(PARAM_KINDS)}.")
            required = entry.get("required", "default" not in entry)
            if not isinstance(required, bool):
                raise ExtensionError(f"{command_id}: 'required' of '{name}' must be true or false.")
            default = entry.get("default")
            if not required and not command_layer._jsonable(default):
                raise ExtensionError(f"{command_id}: the default of '{name}' must be JSON data.")
            choices = entry.get("choices", ())
            description = entry.get("description", "")
            if not isinstance(choices, (list, tuple)) or not isinstance(description, str):
                raise ExtensionError(f"{command_id}: 'choices' of '{name}' is a list and 'description' is text.")
            bounds = {}
            for key in ("minimum", "maximum"):
                value = entry.get(key)
                if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                    raise ExtensionError(f"{command_id}: '{key}' of '{name}' must be a number.")
                bounds[key] = value
            params.append(command_layer.Param(name, kind, required, None if required else default, bounds["minimum"],
                                              bounds["maximum"], tuple(choices), description))
        return tuple(params)

    @staticmethod
    def _check_handler(command_id: str, handler, params) -> None:
        """The handler is handler(editor, **args): its first parameter takes the editor, it accepts every listed
        parameter by name (or **kwargs), and it requires nothing the params do not list."""
        if not callable(handler):
            raise ExtensionError(f"{command_id}: 'handler' must be a callable handler(editor, **args).")
        try:
            parameters = list(inspect.signature(handler).parameters.values())
        except (TypeError, ValueError) as error:
            raise ExtensionError(f"{command_id}: the handler's signature could not be read: {error}") from error
        positional = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        if not parameters or parameters[0].kind not in positional:
            raise ExtensionError(f"{command_id}: the handler's first parameter takes the editor: "
                                 "handler(editor, **args).")
        takes_any = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in parameters)
        named = {p.name: p for p in parameters[1:]
                 if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)}
        missing = [p.name for p in params if p.name not in named and not takes_any]
        if missing:
            raise ExtensionError(f"{command_id}: the handler does not accept the parameter(s) {', '.join(missing)}.")
        listed = {p.name for p in params}
        unlisted = [name for name, p in named.items() if p.default is inspect.Parameter.empty and name not in listed]
        if unlisted:
            raise ExtensionError(f"{command_id}: the handler requires {', '.join(unlisted)}, which 'params' does not "
                                 "list.")

    def register_command(self, spec: dict) -> None:
        """A command-layer command owned by the extension (docs/ASSET_HUB.md section 1): ``spec`` holds id
        ("<prefix>.<verb>", the prefix being the manifest's command_prefix or the extension id with non-letters as
        "_"), title, description, use_when, params (list of dicts), result, reversible, destructive, goals,
        handler(editor, **args) and example ({"fixture", "args", "expect"}). The handler is installed as the Editor
        method ext_<extension id>_<verb>, wrapped like a core command (history, log, listeners) and registered, so
        run, dry_run, Auto Edit plans, headless runs, recipes, the Self-Test and the session's catalog treat it as
        one of the core's. It goes when the extension is deactivated, disabled or removed."""
        self._require("command_layer")
        import command_layer
        from project import Editor
        if not isinstance(spec, dict):
            raise ExtensionError("register_command needs a dict: id, title, description, use_when, params, result, "
                                 "handler, example.")
        unknown = sorted(set(spec) - COMMAND_SPEC_KEYS)
        if unknown:
            raise ExtensionError(f"register_command: unknown field(s) {', '.join(unknown)}; the fields are "
                                 f"{', '.join(sorted(COMMAND_SPEC_KEYS))}.")
        command_id = spec.get("id")
        prefix = command_prefix_for(self._record.manifest)
        if (not isinstance(command_id, str) or not _COMMAND_ID.fullmatch(command_id)
                or command_id.split(".", 1)[0] != prefix):
            raise ExtensionError(f"A command id of {self._record.manifest.name} is '{prefix}.<verb>' (lowercase "
                                 f"letters and '_'), not {command_id!r}.")
        if command_id in self._record.command_ids:
            raise ExtensionError(f"{self._record.manifest.name} registered '{command_id}' already.")
        existing = command_layer.REGISTRY.get(command_id)
        if existing is not None and _COMMAND_OWNERS.get(command_id) != self.ident:
            raise ExtensionError(f"The command '{command_id}' is registered already (by Cutroom or another "
                                 "extension); choose another verb.")
        texts = {}
        for key, limit in (("title", 80), ("description", 2000), ("use_when", 2000), ("result", 500)):
            value = spec.get(key, "none" if key == "result" else None)
            if not isinstance(value, str) or len(value.strip()) < 4 or len(value) > limit:
                raise ExtensionError(f"{command_id}: '{key}' must be a few words (4 to {limit} characters).")
            texts[key] = value.strip()
        flags = {}
        for key, default in (("reversible", True), ("destructive", False)):
            value = spec.get(key, default)
            if not isinstance(value, bool):
                raise ExtensionError(f"{command_id}: '{key}' must be true or false.")
            flags[key] = value
        goals = spec.get("goals", ())
        if not isinstance(goals, (list, tuple)) or not all(isinstance(goal, str) and goal for goal in goals):
            raise ExtensionError(f"{command_id}: 'goals' is a list of goal tags (text).")
        params = self._command_params(command_id, spec.get("params", ()))
        handler = spec.get("handler")
        self._check_handler(command_id, handler, params)
        example = spec.get("example") or {}
        if (not isinstance(example, dict) or not isinstance(example.get("args", {}), dict)
                or example.get("expect", "change") not in ("change", "same")
                or not isinstance(example.get("fixture", "basic"), str)
                or not isinstance(example.get("setup", []), list)
                or set(example) - {"fixture", "args", "expect", "setup"}):
            raise ExtensionError(f"{command_id}: 'example' is {{\"fixture\": name, \"args\": {{...}}, \"expect\": "
                                 "\"change\" or \"same\"}}.")
        if example:
            example = {"fixture": example.get("fixture", "basic"), "args": dict(example.get("args", {})),
                       "expect": example.get("expect", "change"),
                       **({"setup": list(example["setup"])} if example.get("setup") else {})}
        method = command_method(self.ident, command_id)
        if existing is not None:  # This extension's own earlier registration (another manager's): replaced.
            command_layer.unregister(command_id)
            if getattr(Editor.__dict__.get(method), "__command_spec__", None) is existing:
                delattr(Editor, method)
        if method in Editor.__dict__:
            raise ExtensionError(f"{command_id}: the Editor method {method} exists already; choose another verb.")

        def run(editor, *args, **kwargs):
            return handler(editor, *args, **kwargs)
        run.__name__, run.__qualname__, run.__doc__ = method, f"Editor.{method}", texts["description"]
        run.__annotations__ = dict(getattr(handler, "__annotations__", {}))  # For command_args.coerce.
        # The handler's signature with its first parameter as "self", so the wrapper's record of a run (the
        # history, the execution log) holds the arguments alone, as a core command's does. Not functools.wraps:
        # its __wrapped__ would send inspect.getsource to the extension's file, which may be gone (an update, a
        # closed window's extension) while the method is still on the class.
        signature = inspect.signature(handler)
        parameters = list(signature.parameters.values())
        run.__signature__ = signature.replace(parameters=[parameters[0].replace(name="self"), *parameters[1:]])
        command_spec = command_layer.CommandSpec(command_id, method, texts["title"], texts["description"],
                                                 texts["use_when"], params, texts["result"], flags["reversible"],
                                                 flags["destructive"], tuple(goals), example)
        setattr(Editor, method, command_layer._wrap(command_spec, run))
        command_layer.register(command_spec)
        _COMMAND_OWNERS[command_id] = self.ident
        self._record.command_ids.append(command_id)
        self._record.command_specs[command_id] = command_spec

    def register_fixture(self, name: str, factory) -> None:
        """A command fixture for the extension's examples: ``factory() -> (editor, refs)`` under the name
        "<extension id>" or "<extension id>-<suffix>", in command_fixtures.FIXTURES until the extension goes."""
        self._require("command_layer")
        from command_fixtures import FIXTURES
        ident = self.ident
        if not isinstance(name, str) or not (name == ident or (name.startswith(f"{ident}-") and _ID.fullmatch(name))):
            raise ExtensionError(f"A fixture name of {self._record.manifest.name} is '{ident}' or '{ident}-<suffix>', "
                                 f"not {name!r}.")
        if not callable(factory):
            raise ExtensionError("A fixture factory is a callable: factory() -> (editor, refs).")
        if name in self._record.fixtures or (name in FIXTURES and _FIXTURE_OWNERS.get(name) != self.ident):
            raise ExtensionError(f"The fixture '{name}' exists already.")
        FIXTURES[name] = factory  # An earlier registration of this extension (another manager's) is replaced.
        _FIXTURE_OWNERS[name] = self.ident
        self._record.fixtures.append(name)
        self._record.fixture_factories[name] = factory

    # -- v2.1: the content check, the asset library, the playhead ----------
    def check_media(self, path) -> dict:
        """The content policy's verdict on a file (content_policy.check_file, cached per file): {"status": "ok" /
        "held" / "blocked", "score": 0..1}. A held or blocked file is never shown as a result; a file the owner
        confirmed after a hold reads "ok". A missing file is refused before the check."""
        self._require("media_import")
        try:
            path = Path(os.fspath(path))
        except TypeError as error:
            raise ExtensionError("check_media needs a file path.") from error
        if not path.is_file():
            raise ExtensionError(f"check_media: there is no file at {path}.")
        try:
            verdict = self._host("check_media")(path)
        except ExtensionError:
            raise
        except (ValueError, OSError, RuntimeError) as error:  # PolicyError is a ValueError.
            raise ExtensionError(str(error) or type(error).__name__) from error
        if isinstance(verdict, dict):
            status, score = verdict.get("status"), verdict.get("score", 0.0)
        else:
            status, score = getattr(verdict, "status", None), getattr(verdict, "score", 0.0)
        if status == "confirmed":
            status = "ok"
        if status not in ("ok", "held", "blocked"):
            raise ExtensionError(f"The content check gave no verdict for {path.name}.")
        return {"status": status, "score": float(score or 0.0)}

    @property
    def playhead_ms(self) -> int:
        """Where the owner is on the timeline, in ms; 0 on a host without a timeline (the Self-Test, the command
        line). The frame there comes from render.frame(project_snapshot().to_dict(), playhead_ms, out_png)."""
        self._require("read_project")
        service = getattr(self._manager.host, "playhead_ms", None)
        try:
            return max(0, int(service())) if callable(service) else 0
        except (TypeError, ValueError):
            return 0

    # -- v2.2: publishing (step 13) -----------------------------------------
    def _ask(self, name: str, *args):
        """A host service's answer; its refusal (a ValueError, an OSError, a media or content-check error) as an
        ExtensionError with the host's own sentence."""
        import subprocess
        try:
            return self._host(name)(*args)
        except ExtensionError:
            raise
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:  # MediaError: RuntimeError.
            raise ExtensionError(str(error) or type(error).__name__) from error

    @staticmethod
    def _export_values(settings) -> dict:
        """api.export's settings as Export Media's values (quality, width, height, fps, codec, range, reference,
        watermark, overwrite), each checked, so a typo is a sentence before anything renders."""
        from export_dialog import EXPORT_TARGETS
        from frame_rate import canonical_rate
        from media_engine import EXPORT_PRESETS, SOUND_EXPORTS, VIDEO_CODECS
        if settings is None:
            settings = {}
        if not isinstance(settings, dict):
            raise ExtensionError("export needs a dict of settings, for example {\"target\": \"YouTube / web 1080p\"}.")
        unknown = sorted(map(str, set(settings) - set(EXPORT_SETTING_KEYS)))
        if unknown:
            raise ExtensionError(f"export: unknown setting(s) {', '.join(unknown)}; the settings are "
                                 f"{', '.join(EXPORT_SETTING_KEYS)}.")
        values = {"quality": "High", "width": None, "height": None, "codec": "h264"}
        if "target" in settings:
            target = EXPORT_TARGETS.get(settings["target"]) if isinstance(settings["target"], str) else None
            if target is None:
                raise ExtensionError(f"export: the target {settings['target']!r} is not one of Export Media's: "
                                     f"{'; '.join(EXPORT_TARGETS)}.")
            size = target["size"] or (None, None)
            values.update(quality=target["quality"], codec=target["codec"], width=size[0], height=size[1])
        if ("width" in settings) != ("height" in settings):
            raise ExtensionError("export: give both width and height (or neither, for the sequence's size).")
        if "width" in settings:
            size = (settings["width"], settings["height"])
            if any(type(side) is not int or not 16 <= side <= 8192 or side % 2 for side in size):
                raise ExtensionError("export: width and height are even whole numbers of pixels, 16 to 8192.")
            values.update(width=size[0], height=size[1])
        if "quality" in settings:
            if not isinstance(settings["quality"], str) or settings["quality"] not in EXPORT_PRESETS:
                raise ExtensionError(f"export: the quality is one of {', '.join(EXPORT_PRESETS)}.")
            values["quality"] = settings["quality"]
        if "codec" in settings:
            if not isinstance(settings["codec"], str) or settings["codec"] not in (*VIDEO_CODECS, *SOUND_EXPORTS):
                raise ExtensionError(f"export: the codec is one of {', '.join((*VIDEO_CODECS, *SOUND_EXPORTS))}.")
            values["codec"] = settings["codec"]
        if "fps" in settings:
            try:
                if isinstance(settings["fps"], bool):
                    raise ValueError("a frame rate is a number")
                values["fps"] = canonical_rate(settings["fps"])
            except (ValueError, TypeError, ZeroDivisionError) as error:
                raise ExtensionError(f"export: {settings['fps']!r} is not a frame rate (a whole number such as 30, "
                                     "or an exact ratio such as \"30000/1001\").") from error
        values["range"] = settings.get("range", "all")
        if values["range"] not in ("all", "in-out"):
            raise ExtensionError("export: the range is \"all\" (the whole timeline) or \"in-out\" (Timeline In to "
                                 "Out).")
        for key, default in (("fast", True), ("watermark", False), ("overwrite", False)):
            if not isinstance(settings.get(key, default), bool):
                raise ExtensionError(f"export: '{key}' is true or false.")
        values["reference"] = not settings.get("fast", True)  # Export Media's "Reference quality" box.
        values["watermark"] = settings.get("watermark", False)
        values["overwrite"] = settings.get("overwrite", False)
        return values

    def export(self, settings: dict | None, out_path, progress=None, cancel=None) -> Path:
        """The app's export of the open project through Export Media's own work (media_engine.render_project with
        the same options, the timeline In / Out window, the content policy's final check), on the calling thread:
        call it inside run_job's work and hand on its cancel event and progress. ``settings``: ``target`` (a name of
        export_dialog.EXPORT_TARGETS) or ``width`` / ``height`` / ``quality`` / ``codec`` (a target's values can be
        overridden one by one), ``fps`` (default the sequence's), ``fast`` (default True; False is Export Media's
        Reference quality), ``range`` ("all" or "in-out"), ``watermark`` (the Brand Kit's, default False) and
        ``overwrite`` (default False: an existing file is refused). The written file's path; a blocked export is
        refused with the content policy's sentence and its file removed."""
        self._require("render")
        from export_dialog import output_suffix
        values = self._export_values(settings)
        try:
            path = Path(os.fspath(out_path))
        except TypeError as error:
            raise ExtensionError("export needs an output file path.") from error
        suffix = output_suffix(values["codec"])
        if path.suffix.lower() != suffix:
            raise ExtensionError(f"A {values['codec']} export is written to a {suffix} file; name the output "
                                 f"'{path.with_suffix(suffix).name}'.")
        if path.exists() and (not path.is_file() or not values["overwrite"]):
            raise ExtensionError(f"There is {'a file' if path.is_file() else 'a folder'} at {path} already; choose "
                                 "another name" + (" or pass \"overwrite\": True." if path.is_file() else "."))
        if progress is not None and not callable(progress):
            raise ExtensionError("export: progress is a callable progress(percent) or None.")
        if cancel is not None and not callable(getattr(cancel, "is_set", None)):
            raise ExtensionError("export: cancel is an event with is_set() (run_job's cancel_event) or None.")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ExtensionError(f"The folder {path.parent} could not be made: {error}") from error
        written = self._ask("export_project", values, path, progress, cancel)
        if not written:
            raise ExtensionError("The export wrote no file.")
        return Path(written)

    def analyze_loudness(self, path) -> dict:
        """The loudness of a media file (EBU R128, media_engine.analyze_loudness): {"integrated_lufs",
        "threshold_lufs", "loudness_range_lu", "peak_dbfs", "unit"}. A file without sound is refused."""
        self._require("render")
        import subprocess
        import media_engine
        try:
            path = Path(os.fspath(path))
        except TypeError as error:
            raise ExtensionError("analyze_loudness needs a file path.") from error
        if not path.is_file():
            raise ExtensionError(f"analyze_loudness: there is no file at {path}.")
        try:
            return dict(media_engine.analyze_loudness(path))
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as error:
            raise ExtensionError(str(error) or type(error).__name__) from error

    def markers(self) -> list[dict]:
        """The open sequence's markers by time: [{"position_ms", "name", "color", "duration_ms", "comment"}] (for
        chapters; the last three since UI_GAP row 25 - a host without them gives a purple point marker)."""
        self._require("read_project")
        return [{"position_ms": int(marker["position_ms"]), "name": str(marker["name"]),
                 "color": str(marker.get("color", "purple")), "duration_ms": int(marker.get("duration_ms", 0)),
                 "comment": str(marker.get("comment", ""))}
                for marker in self._ask("markers")]

    def sequence(self) -> dict:
        """The open sequence's shape: {"name", "width", "height", "fps", "duration_ms", "in_ms", "out_ms"}; out_ms is
        the length when no Out point is set (the project's own name is project_snapshot().name)."""
        self._require("read_project")
        shape = self._ask("sequence_shape")
        return {"name": str(shape["name"]), "width": int(shape["width"]), "height": int(shape["height"]),
                "fps": float(shape["fps"]), "duration_ms": int(shape["duration_ms"]), "in_ms": int(shape["in_ms"]),
                "out_ms": int(shape["out_ms"])}

    def transcript(self, max_chars: int = 6000) -> str:
        """The timeline's transcript, one "[start-end] text" line per cue on timeline time, at most ``max_chars``
        characters (the start of a longer one); "" when no clip has a transcript."""
        self._require("read_project")
        if type(max_chars) is not int or not 1 <= max_chars <= 200000:
            raise ExtensionError("transcript: max_chars is a whole number from 1 to 200000.")
        return str(self._ask("transcript_text", max_chars))

    def caption_texts(self) -> list[dict]:
        """The caption tracks' text clips by time: [{"start_ms", "end_ms", "text"}]."""
        self._require("read_project")
        return [{"start_ms": int(cue["start_ms"]), "end_ms": int(cue["end_ms"]), "text": str(cue["text"])}
                for cue in self._ask("caption_texts")]

    def spelling_flags(self, texts) -> list[dict]:
        """The misspellings Vidu's memory knows (the owner's corrections) in ``texts`` (a list of texts, or one):
        [{"text", "wrong", "right"}], "wrong" as the text writes it. [] when Vidu is not there (a host without it)."""
        self._require("read_project")
        if isinstance(texts, str):
            texts = [texts]
        if not isinstance(texts, (list, tuple)) or not all(isinstance(text, str) for text in texts):
            raise ExtensionError("spelling_flags needs a list of texts.")
        if not callable(getattr(self._manager.host, "spelling_flags", None)):
            return []
        return [{"text": str(flag["text"]), "wrong": str(flag["wrong"]), "right": str(flag["right"])}
                for flag in self._ask("spelling_flags", list(texts))]

    def frame(self, at_ms: int, out_png, height: int | None = 720) -> Path:
        """One paused frame of the open project as a PNG, ``height`` pixels high (None: the sequence's height); a
        time past the end gives the last frame (for a thumbnail: render.frame on the project's snapshot)."""
        self._require("render")
        if type(at_ms) is not int or at_ms < 0:
            raise ExtensionError("frame: at_ms is a time in ms, 0 or more.")
        if height is not None and (type(height) is not int or not 16 <= height <= 4320):
            raise ExtensionError("frame: height is a number of pixels from 16 to 4320, or None.")
        try:
            path = Path(os.fspath(out_png))
        except TypeError as error:
            raise ExtensionError("frame needs an output .png path.") from error
        if path.suffix.lower() != ".png":
            raise ExtensionError(f"frame writes a PNG; name the output '{path.with_suffix('.png').name}'.")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ExtensionError(f"The folder {path.parent} could not be made: {error}") from error
        return Path(self._ask("frame_at", at_ms, path, height))

    def open_url(self, url: str) -> None:
        """A web page (a platform's sign-in page) in the owner's browser; http:// and https:// addresses only."""
        self._require("network")
        from urllib.parse import urlsplit
        if (not isinstance(url, str) or not url or len(url) > 8000
                or any(ord(character) <= 32 or ord(character) == 127 for character in url)):
            raise ExtensionError("open_url needs a web address without spaces, for example 'https://example.com/'.")
        try:
            parts = urlsplit(url)
            host = parts.hostname
        except ValueError as error:
            raise ExtensionError(f"open_url: {url[:80]!r} is not a web address.") from error
        if parts.scheme.lower() not in ("http", "https") or not host:
            raise ExtensionError(f"open_url opens web pages only (http:// or https://), not {url[:80]!r}.")
        self._ask("open_url", url)

    # -- v2.3: vision (step 14) ---------------------------------------------
    def thumbnail_scores(self, count: int = 6) -> list[dict]:
        """The open project's best thumbnail frames, best first: [{"ms" (timeline time), "score" (0..1), "why"
        (a sentence: sharp, well exposed, a face near a third line...)}], spaced apart; [] when the timeline shows no
        picture from a file. The first call on new footage reads its frames (seconds per minute of video): call it
        inside api.run_job's work. The frame itself comes from api.frame(ms, out_png)."""
        self._require("read_project")
        if type(count) is not int or not 1 <= count <= THUMBNAIL_COUNT:
            raise ExtensionError(f"thumbnail_scores: count is a whole number from 1 to {THUMBNAIL_COUNT}.")
        return [{"ms": int(item["ms"]), "score": float(item["score"]), "why": str(item["why"])}
                for item in self._ask("thumbnail_scores", count)]

    # -- v2.5: publishing approvals (plan v2 B11) ---------------------------
    def export_audits(self, project_id: str = "", limit: int = 20) -> list[dict]:
        """The export audit's records (export_audit.AuditLog, <data>/export_audits.jsonl), newest first, of one
        video when ``project_id`` is given: {"id", "time", "project_id", "project", "file", "source", "status",
        "found", "repaired", "left", "error"} and, when the owner kept a failing export anyway (decision R21), its
        "override" ({"by", "time", "ids"}). Read-only."""
        self._require("read_project")
        if not isinstance(project_id, str) or type(limit) is not int or not 1 <= limit <= 200:
            raise ExtensionError("export_audits: project_id is text and limit a whole number from 1 to 200.")
        import export_audit
        records = export_audit.AuditLog(self._manager.data_root.parent).records()
        if project_id:
            records = [record for record in records if record.get("project_id") == project_id]
        return records[::-1][:limit]

    # -- v2: panels -------------------------------------------------------
    def add_panel(self, key: str, title: str, factory) -> None:
        """A lazy docked panel ``ext_<id>_<key>`` (built by ``factory()`` the first time it shows) with a Window
        menu toggle; shown in the Graphics workspace by default."""
        self._require("panel")
        if not isinstance(key, str) or not _KEY.fullmatch(key):
            raise ExtensionError("A panel key is 1-32 lowercase letters, digits, '_' or '-'.")
        if not isinstance(title, str) or not title.strip() or len(title) > 60 or not callable(factory):
            raise ExtensionError("A panel needs a short title and a factory that returns a widget.")
        if any(existing == key for existing, _title, _factory in self._record.panels):
            raise ExtensionError(f"The panel '{key}' exists already.")
        self._host("add_extension_panel")(self.ident, key, title.strip(), factory)
        self._record.panels.append((key, title.strip(), factory))

    def show_panel(self, key: str) -> None:
        """Show one of the extension's panels and bring it to the front."""
        self._require("panel")
        if not any(existing == key for existing, _title, _factory in self._record.panels):
            raise ExtensionError(f"No panel '{key}' was added by {self._record.manifest.name}.")
        self._host("show_extension_panel")(self.ident, key)

    # -- v2: media, jobs --------------------------------------------------
    def import_media(self, paths) -> list[str]:
        """Import files through the app's import (probe, content policy, Media Bin); the new source ids. A file the
        content policy blocks refuses the whole call."""
        self._require("media_import")
        if isinstance(paths, (str, os.PathLike)):
            paths = [paths]
        try:
            paths = [os.fspath(path) for path in paths]
        except TypeError as error:
            raise ExtensionError("import_media needs a list of file paths.") from error
        if not paths:
            raise ExtensionError("import_media needs at least one file path.")
        try:
            return list(self._host("import_paths")(paths))
        except ExtensionError:
            raise
        except (ValueError, OSError) as error:
            raise ExtensionError(str(error) or type(error).__name__) from error

    def run_job(self, work, done, failed=None, label: str = "") -> None:
        """``work(cancel_event, progress)`` on a worker thread; ``done(result)`` or ``failed(message)`` on the UI
        thread. An exception in done / failed is isolated like a command's (the extension is disabled for the
        session)."""
        self._require("background_jobs")
        if not callable(work) or not callable(done) or not (failed is None or callable(failed)):
            raise ExtensionError("run_job needs callables: work(cancel_event, progress), done(result), failed(message).")
        label = str(label or "").strip()[:80] or f"{self._record.manifest.name} is working"
        manager, ident = self._manager, self.ident

        def finished(result):
            manager.run_command(ident, done, result)

        def failure(message):
            if failed is not None:
                manager.run_command(ident, failed, str(message))
            else:
                manager.host.show_status(f"{self._record.manifest.name}: {str(message)[:300]}")
        self._host("start_background")(work, finished, failure, label)

    # -- v2: data, settings, context ---------------------------------------
    @property
    def data_dir(self) -> Path:
        """``<data>/extensions-data/<id>``: kept across updates, removed with the extension unless its data is kept."""
        return self._manager.data_dir_for(self.ident)

    @property
    def settings(self) -> ExtensionSettings:
        if self._settings is None:
            self._settings = ExtensionSettings(self.data_dir / "settings.json")
        return self._settings

    def brand_kit(self) -> dict | None:
        """The open project's resolved Brand Kit, or None without one."""
        self._require("read_project")
        return self._host("brand_kit_payload")()

    def selected_clip_ids(self) -> list[str]:
        """The timeline's selected clip ids (the current clip alone when nothing is multi-selected); [] without a
        selection, and on a host without a timeline (the Self-Test, the command line)."""
        self._require("read_project")
        service = getattr(self._manager.host, "selected_clip_ids", None)
        return [str(ident) for ident in (service() if callable(service) else [])]

    @property
    def app_version(self) -> str:
        from version import APP_VERSION
        return APP_VERSION


class ExtensionManager:
    """Install, enable/disable, remove and activate extensions."""

    def __init__(self, directory: Path, host, data_root: Path | None = None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        # v1 host: project_copy(), apply_edit(op), show_status(text). v2 adds editor, data_dir, auto_edit.settings,
        # run_command, provider_consent, add_extension_panel, remove_extension_panels, show_extension_panel,
        # import_paths, start_background, brand_kit_payload, selected_clip_ids (docs/EXTENSION_API_V2.md section
        # 3); v2.1 adds check_media(path), asset_library(), playhead_ms(); v2.2 and v2.3 the publishing and vision
        # reads; v2.4 skill_store() (and skills_changed(), when the host shows the library); v2.5 video_provider(task)
        # (api.providers.for_video). A call whose service the host lacks raises ExtensionError (selected_clip_ids and
        # playhead_ms answer [] and 0 instead).
        self.host = host
        # Each extension's own data lives beside, not inside, the extensions folder: an update replaces the
        # extension's folder whole and must keep its data.
        root = data_root or getattr(host, "data_dir", None) or self.directory.parent
        self.data_root = Path(root) / "extensions-data"
        self.state_path = self.directory / "extensions-state.json"
        self.records: dict[str, InstalledExtension] = {}
        self.refresh()

    def data_dir_for(self, ident: str) -> Path:
        if not _ID.fullmatch(ident):
            raise ExtensionError("Invalid extension id.")
        path = self.data_root / ident
        path.mkdir(parents=True, exist_ok=True)
        return path

    # -- state ---------------------------------------------------------
    def _state(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return {k: bool(v.get("enabled")) for k, v in data.get("extensions", {}).items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save_state(self) -> None:
        payload = {"format": "cutroom-local-extensions", "version": 1,
                   "extensions": {key: {"enabled": record.enabled} for key, record in self.records.items()}}
        descriptor, name = tempfile.mkstemp(prefix=".state.", suffix=".tmp", dir=self.directory)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, indent=2)
            os.replace(name, self.state_path)
        finally:
            Path(name).unlink(missing_ok=True)

    def refresh(self) -> None:
        """Read the extension folders again. A record that exists already keeps its object, and with it what the
        running extension registered (menu commands, panels, its module, command-layer commands and fixtures),
        and takes the folder's current manifest: installing a second extension must not forget the first one's
        state (before step 12 every record was rebuilt, so the first extension's menu entries and panels were
        lost to the manager until a restart)."""
        enabled = self._state()
        records = {}
        for folder in sorted(p for p in self.directory.iterdir() if p.is_dir() and not p.name.startswith(".")):
            try:
                manifest = read_manifest(folder)
                if manifest.id != folder.name:
                    raise ExtensionError("The folder name does not match the extension id.")
                record = self.records.get(manifest.id) or InstalledExtension(manifest, folder, False)
                record.manifest, record.folder = manifest, folder
                record.enabled, record.version_error = enabled.get(manifest.id, False), version_problem(manifest)
                records[manifest.id] = record
            except ExtensionError as error:
                logging.getLogger("cutroom").warning("Ignoring extension folder %s: %s", folder, error)
        self.records = records

    @property
    def undecided(self) -> list[str]:
        """Folders that arrived without the owner's word (an extension's own installer copies its package here):
        off until the owner answers the trust question the window asks once; set_enabled (and install) record the
        answer in the state file, which is why this is read from the file each time."""
        decided = self._state()
        return [ident for ident in self.records if ident not in decided]

    # -- install / remove ----------------------------------------------
    def inspect_package(self, path: Path) -> tuple[Manifest, Path, tempfile.TemporaryDirectory | None]:
        """Validate a folder or .zip without installing; returns manifest + staged folder."""
        path = Path(path)
        if path.is_dir():
            size, count = _package_size(path)
            if size > MAX_PACKAGE_BYTES or count > MAX_FILES:
                raise ExtensionError("The extension package is too large.")
            return read_manifest(path), path, None
        if path.suffix.lower() != ".zip" or not path.is_file():
            raise ExtensionError("Choose an extension folder or a .zip file.")
        staging = tempfile.TemporaryDirectory(prefix="cutroom-extension-")
        root = Path(staging.name)
        try:
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_PACKAGE_BYTES:
                    raise ExtensionError("The extension package is too large.")
                for info in infos:
                    name = PurePosixPath(info.filename)
                    if name.is_absolute() or ".." in name.parts or ":" in info.filename or (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ExtensionError("The .zip contains an unsafe path or link.")
                archive.extractall(root)
        except zipfile.BadZipFile as error:
            staging.cleanup()
            raise ExtensionError(f"Not a valid .zip file: {error}") from error
        except ExtensionError:
            staging.cleanup()
            raise
        folder = root
        children = [p for p in root.iterdir()]
        if not (root / MANIFEST).is_file() and len(children) == 1 and children[0].is_dir():
            folder = children[0]  # A single wrapping folder is allowed.
        try:
            return read_manifest(folder), folder, staging
        except ExtensionError:
            staging.cleanup()
            raise

    def install(self, path: Path, *, enable: bool = True, replace: bool = False) -> InstalledExtension:
        """Install (or with ``replace`` update) from a folder or .zip. An extension whose cutroom_versions excludes
        this Cutroom is refused here with the reason; an update keeps the extension's data folder."""
        manifest, folder, staging = self.inspect_package(path)
        try:
            problem = version_problem(manifest)
            if problem:
                raise ExtensionError(problem)
            target = (self.directory / manifest.id).resolve()
            if target.parent != self.directory.resolve():
                raise ExtensionError("Invalid extension id.")
            if target.exists() and not replace:
                raise ExtensionError(f"'{manifest.name}' is already installed. Remove it first or choose replace.")
            temporary = Path(tempfile.mkdtemp(prefix=f".{manifest.id}.", dir=self.directory))
            shutil.copytree(folder, temporary, dirs_exist_ok=True)
            if target.exists():
                self.deactivate(manifest.id)
                shutil.rmtree(target)
            file_moves.replace(temporary, target)  # A scanner's brief hold on the new folder is waited out.
        finally:
            if staging is not None:
                staging.cleanup()
        self.refresh()
        record = self.records[manifest.id]
        record.enabled = enable
        self._save_state()
        if enable:
            self.activate(manifest.id)
        return record

    def remove(self, ident: str, *, keep_data: bool = False) -> None:
        """Remove the extension's files (its panels and menu entries go with its deactivation) and, unless the
        owner keeps it, its data folder. Projects are never touched."""
        record = self.records.get(ident)
        if record is None:
            raise ExtensionError("That extension is not installed.")
        target = record.folder.resolve()
        if target.parent != self.directory.resolve():
            raise ExtensionError("Refusing to remove a folder outside the extensions directory.")
        self.deactivate(ident)
        shutil.rmtree(target)
        del self.records[ident]
        self._save_state()
        data = (self.data_root / ident).resolve()
        if not keep_data and data.parent == self.data_root.resolve() and data.is_dir():
            shutil.rmtree(data, ignore_errors=True)

    def set_enabled(self, ident: str, enabled: bool) -> None:
        record = self.records[ident]
        record.enabled = bool(enabled)
        self._save_state()
        if enabled:
            self.activate(ident)
        else:
            self.deactivate(ident)

    # -- activation ----------------------------------------------------
    @staticmethod
    def _load_module(record: InstalledExtension):
        name = f"cutroom_extension_{record.manifest.id.replace('.', '_').replace('-', '_')}"
        spec = importlib.util.spec_from_file_location(name, record.folder / record.manifest.entry)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def activate(self, ident: str) -> bool:
        """Load the entry and run ``activate(api)``. An extension whose cutroom_versions excludes this Cutroom is
        not activated: its record shows the reason (the manager lists it; start-up says so in the status bar)."""
        record = self.records[ident]
        self.deactivate(ident)  # A clean slate: no commands or panels of an earlier activation.
        record.error = ""
        if record.version_error:
            record.error = record.version_error
            return False
        try:
            module = self._load_module(record)
            if not callable(getattr(module, "activate", None)):
                raise ExtensionError("The entry file must define activate(api).")
            record.module = module
            module.activate(ExtensionAPI(self, record))
        except Exception as error:  # Extension code is untrusted for stability.
            self.deactivate(ident)  # Half-added panels and commands go too.
            record.error = f"{type(error).__name__}: {error}"
            logging.getLogger("cutroom").exception("Extension %s failed to activate", ident)
            return False
        return True

    @staticmethod
    def _release_commands(record: InstalledExtension) -> None:
        """The extension's command-layer commands and fixtures go: each command unregistered and its Editor method
        deleted (dispatch sites then say "Unknown command"), each fixture taken out of command_fixtures.FIXTURES.
        Only this record's own registrations: one the same extension made again through a newer manager stays."""
        if record.command_ids:
            import command_layer
            from project import Editor
            for command_id in record.command_ids:
                spec = record.command_specs.get(command_id)
                if command_layer.REGISTRY.get(command_id) is not spec:
                    continue
                command_layer.unregister(command_id)
                _COMMAND_OWNERS.pop(command_id, None)
                method = command_method(record.manifest.id, command_id)
                if getattr(Editor.__dict__.get(method), "__command_spec__", None) is spec:
                    delattr(Editor, method)
        if record.fixtures:
            from command_fixtures import FIXTURES
            for name in record.fixtures:
                if FIXTURES.get(name) is record.fixture_factories.get(name):
                    FIXTURES.pop(name, None)
                    _FIXTURE_OWNERS.pop(name, None)
        record.command_ids, record.fixtures = [], []
        record.command_specs, record.fixture_factories = {}, {}

    def deactivate(self, ident: str) -> None:
        record = self.records.get(ident)
        if record is None:
            return
        record.commands = []
        record.module = None
        self._release_commands(record)
        if record.panels:
            record.panels = []
            remover = getattr(self.host, "remove_extension_panels", None)
            if remover is not None:
                try:
                    remover(ident)
                except Exception:  # The window's bookkeeping must never stop a removal.
                    logging.getLogger("cutroom").exception("Extension %s panels could not be removed", ident)

    def activate_enabled(self) -> None:
        for ident, record in self.records.items():
            if record.enabled:
                self.activate(ident)

    def incompatible(self) -> list[InstalledExtension]:
        """Enabled extensions this Cutroom's version cannot run (for the start-up message)."""
        return [record for record in self.records.values() if record.enabled and record.version_error]

    def run_command(self, ident: str, callback, *args) -> bool:
        """Run extension code (a command, a job's done / failed) isolated: an exception disables the extension for
        the session and shows the reason, the app keeps running."""
        record = self.records.get(ident)
        try:
            callback(*args)
            return True
        except Exception as error:
            if record is not None:
                record.error = f"{type(error).__name__}: {error}"
                record.commands = []  # Disabled for this session; re-enable to retry.
                self._release_commands(record)  # Its command-layer commands too: no plan runs a broken extension.
            logging.getLogger("cutroom").exception("Extension %s command failed", ident)
            self.host.show_status(f"Extension command failed and was disabled for this session: {error}")
            return False

    def run_self_check(self, ident: str) -> dict:
        """Run the extension's ``self_check(api)`` (manifest ``"self_check": true``) and return its dict. A failure
        or an exception comes back as ``{"ok": False, "error": ...}``, so the Self-Test reports it without a crash;
        an extension that declares no check reports ``{"ok": True, "skipped": True}``."""
        record = self.records.get(ident)
        if record is None:
            return {"ok": False, "error": "That extension is not installed."}
        if record.version_error:
            return {"ok": False, "error": record.version_error}
        if not record.manifest.self_check:
            return {"ok": True, "skipped": True, "detail": f"{record.manifest.name} declares no self_check."}
        try:
            module = record.module or self._load_module(record)
            check = getattr(module, "self_check", None)
            if not callable(check):
                raise ExtensionError("The manifest says self_check, but the entry file defines no self_check(api).")
            result = check(ExtensionAPI(self, record))
            if not isinstance(result, dict) or "ok" not in result:
                raise ExtensionError("self_check must return a dict with 'ok' (and 'detail' or 'error').")
            return dict(result)
        except Exception as error:
            logging.getLogger("cutroom").exception("Extension %s self_check failed", ident)
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
