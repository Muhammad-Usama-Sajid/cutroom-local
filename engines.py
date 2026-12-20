"""Motion graphics engines: Remotion and HyperFrames called as outside programs (the owner's decisions R20, Q17, X5
and 58; the research and licences in docs/RENDER_ENGINES.md, how to use it in docs/ENGINES.md).

Cutroom never ships an engine. The owner installs one himself (Node.js plus the engine's npm packages in a folder of
his own); Cutroom only finds it, lists its compositions and runs its command-line renderer, like any outside program.

  Folders     EngineRunner.from_settings(data_dir): the folders in "<data folder>/engines.json" ({"folders": [...],
              "node": ""}), then the CUTROOM_ENGINES environment variable (folders split by ";"), then
              %USERPROFILE%\\CutroomEngines. Never a fixed user path in the code.
  Projects    find_projects(): "<folder>/remotion/<project>" (node_modules/@remotion/cli and src/index.ts) and
              "<folder>/hyperframes/<project>" (index.html with data-composition-id; node_modules/hyperframes beside
              the projects). A HyperFrames collection "<folder>/hyperframes/<collection>/<page>/index.html" (marked
              by its made.json: the pages Claude made, hyperframes_maker.py) gives one composition per page, named
              "<collection>/<page>"; its shared fonts folder goes into every page's job.
  Compositions  Read from the files, without Node: Remotion's <Composition id=... width=... defaultProps=...> in
              src/, HyperFrames' data-composition-variables in index.html. A setting's kind comes from its default:
              "#rrggbb" = colour, true / false = switch, a number, fontFamily / fontFile = font, other words = text.
  Render      One render at a time (_RENDER_LOCK), at the sequence's size and frame rate, to ProRes 4444 with alpha
              (a .mov the native decoder reads with its alpha). Progress from the engine's "Rendered 12/90" lines,
              cancel and a time cap (both end the whole process tree: the browser outlives its parent), one retry on
              the failures seen when memory is short, and the result checked with ffprobe (codec, alpha, size,
              frames) - never the exit code alone. A content key (engine, version, composition files, settings,
              size, rate, font) names the file, so the same request again reuses it.
  Fonts       Urdu words get Cutroom's Noto Nastaliq Urdu when no font is chosen. HyperFrames: Cutroom renders a COPY
              of the composition (the job folder) with the font file and an @font-face; Urdu settings also get
              "unicode-bidi: plaintext", so a line starting in Urdu runs right to left. Remotion: only through the
              composition's own fontFamily / fontFile settings (Cutroom copies the file into its public/ folder);
              a composition without them keeps its own font (Chrome still shapes Urdu right to left, in a Naskh
              fallback).
  Safety      A HyperFrames page that mentions GSAP is refused (its licence; RENDER_ENGINES.md section 4); Cutroom
              never runs npx, init or add, never passes Remotion a licence key (that would send telemetry), and turns
              HyperFrames' telemetry, update and skill checks off.
  Command     engine.render_layer (Editor.render_engine_layer): render, then ONE undo that adds the file to the Media
              Bin and places it on a new "Motion graphics" video track on top, sound off. Owner-only
              (auto_plan.NOT_FOR_MODELS): it runs outside programs for up to minutes, and Remotion's free licence is
              the owner's own. Tests and the command's example use FakeRunner (no Node).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

KINDS = ("remotion", "hyperframes")
TITLES = {"remotion": "Remotion", "hyperframes": "HyperFrames"}
LICENCES = {"remotion": "Remotion License (free for individuals and companies of up to 3 people; a company licence "
                        "above that): https://www.remotion.dev/docs/license",
            "hyperframes": "Apache-2.0: https://github.com/heygen-com/hyperframes/blob/main/LICENSE"}
SETTINGS_FILE = "engines.json"
ENV_FOLDERS = "CUTROOM_ENGINES"
DEFAULT_FOLDER_NAME = "CutroomEngines"
TRACK_NAME = "Motion graphics"
WRITER_VERSION = 1
MAX_TEXT = 500
MIN_TIMEOUT_S = 120.0
SECONDS_PER_SECOND = 30.0       # The time cap: 30 s of rendering per second of motion, at least MIN_TIMEOUT_S.
# A render past its time cap runs once more with this many times the cap (proof run 6, 4 Dec 2026: on a busy PC both
# of the design's animations stopped at 120 s and the edit lost its best pieces).
SLOW_RETRY_FACTOR = 2.0
RETRY_WAIT_S = 3.0
MAX_GROW = 2.0  # engine.render_layer's "grow": the placed clip at most this much larger around its place.
# Failures seen on the 8 GB laptop when memory was short (RENDER_ENGINES.md section 2): retried once.
TRANSIENT = ("malloc of size", "Error encoding alpha frame", "spawn UNKNOWN",
             "cannot execute the specified program")
QUIET_ENVIRONMENT = {"HYPERFRAMES_NO_TELEMETRY": "1", "DO_NOT_TRACK": "1", "HYPERFRAMES_SKIP_SKILLS": "1",
                     "HYPERFRAMES_NO_UPDATE_CHECK": "1", "npm_config_update_notifier": "false",
                     "npm_config_ignore_scripts": "true"}
JOB_SKIP = {"node_modules", "out", "renders", ".hyperframes", ".git", "props"}
# A HyperFrames collection: "<folder>/hyperframes/<collection>/<page>/index.html", marked by this index file (the
# pages Claude made: hyperframes_maker.py). Its shared "fonts" folder is copied into every page's job.
COLLECTION_INDEX = "made.json"
COLLECTION_SHARED = ("fonts",)

NO_ENGINE = ("No motion graphics engine was found. Install Remotion or HyperFrames into a folder (see docs/ENGINES.md) "
             "and add the folder in engines.json, or set CUTROOM_ENGINES.")
NO_NODE = "Node.js was not found. Install it from nodejs.org, or name node.exe in engines.json."

_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_RENDERED = re.compile(r"Rendered (\d+)\s*/\s*(\d+)")
_ENCODED = re.compile(r"Encoded (\d+)\s*/\s*(\d+)")
_FRACTION = re.compile(r"(?<![\d.])(\d+)\s*/\s*(\d+)(?![\d.])")
_PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_RENDER_LOCK = threading.Lock()


class EngineError(ValueError):
    """A plain sentence the owner reads (also what the command reports)."""


class TimedOut(EngineError):
    """An engine ran past its time cap and was stopped (run_process)."""


class Cancelled(EngineError):
    pass


# ----------------------------------------------------------------------------- settings and finding engines
def load_settings(data_dir) -> dict:
    """{"folders": [...], "node": ""} from "<data_dir>/engines.json" (empty when it is missing or damaged)."""
    if not data_dir:
        return {"folders": [], "node": ""}
    try:
        data = json.loads((Path(data_dir) / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"folders": [], "node": ""}
    folders = data.get("folders") if isinstance(data, dict) else None
    node = data.get("node") if isinstance(data, dict) else ""
    return {"folders": [str(item) for item in folders or [] if isinstance(item, str) and item.strip()],
            "node": node if isinstance(node, str) else ""}


def save_settings(data_dir, folders, node: str = "") -> Path:
    """Write "<data_dir>/engines.json" (Preferences or the owner's own edit)."""
    path = Path(data_dir) / SETTINGS_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"folders": [str(item) for item in folders], "node": str(node or "")}
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def default_folders(data_dir=None, environ=None) -> list[Path]:
    """The folders searched for engines, in order, each once: the settings file's, CUTROOM_ENGINES's, then
    %USERPROFILE%\\CutroomEngines."""
    environ = os.environ if environ is None else environ
    names = list(load_settings(data_dir)["folders"])
    names += [item for item in str(environ.get(ENV_FOLDERS, "")).split(os.pathsep) if item.strip()]
    home = environ.get("USERPROFILE") or environ.get("HOME") or str(Path.home())
    names.append(str(Path(home) / DEFAULT_FOLDER_NAME))
    found, seen = [], set()
    for name in names:
        path = Path(name.strip()).expanduser()
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            found.append(path)
    return found


def find_node(setting: str = "", environ=None) -> str | None:
    """node.exe: the setting, the PATH, then "%ProgramFiles%\\nodejs"."""
    environ = os.environ if environ is None else environ
    if setting and Path(setting).is_file():
        return str(Path(setting))
    found = shutil.which("node", path=environ.get("PATH"))
    if found:
        return found
    for variable in ("ProgramFiles", "ProgramW6432"):
        if environ.get(variable):
            candidate = Path(environ[variable]) / "nodejs" / "node.exe"
            if candidate.is_file():
                return str(candidate)
    return None


@dataclass
class EngineProject:
    kind: str           # "remotion" or "hyperframes"
    name: str           # The project folder's name ("lower-third")
    folder: Path        # The project (Remotion: its root; HyperFrames: the folder with index.html)
    cli: Path           # The engine's command-line script node runs
    version: str
    entry: Path | None = None  # Remotion's entry file (src/index.ts)


def _version(package_json: Path) -> str:
    try:
        return str(json.loads(package_json.read_text(encoding="utf-8")).get("version") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def find_projects(folders) -> list[EngineProject]:
    """Every engine project in ``folders`` (see the module's notes), Remotion first."""
    projects = []
    for root in folders:
        root = Path(root)
        remotion = root / "remotion"
        if remotion.is_dir():
            for folder in sorted(path for path in remotion.iterdir() if path.is_dir()):
                cli = folder / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
                entry = next((folder / "src" / f"index.{suffix}" for suffix in ("ts", "tsx", "js", "jsx")
                              if (folder / "src" / f"index.{suffix}").is_file()), None)
                if cli.is_file() and entry is not None:
                    version = _version(folder / "node_modules" / "remotion" / "package.json")
                    projects.append(EngineProject("remotion", folder.name, folder, cli, version, entry))
        hyper = root / "hyperframes"
        cli = hyper / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
        if hyper.is_dir() and cli.is_file():
            version = _version(hyper / "node_modules" / "hyperframes" / "package.json")
            for folder in sorted(path for path in hyper.iterdir() if path.is_dir()):
                if _is_page(folder):
                    projects.append(EngineProject("hyperframes", folder.name, folder, cli, version))
                elif (folder / COLLECTION_INDEX).is_file():  # A collection: one page per sub-folder.
                    projects += [EngineProject("hyperframes", folder.name, page, cli, version)
                                 for page in sorted(path for path in folder.iterdir() if path.is_dir())
                                 if _is_page(page)]
    return projects


def _is_page(folder: Path) -> bool:
    page = folder / "index.html"
    return page.is_file() and "data-composition-id" in page.read_text(encoding="utf-8", errors="replace")


def engine_root(project: EngineProject) -> Path:
    """The "<folder>/hyperframes" (or "<folder>/remotion/<project>") folder that holds the engine's node_modules:
    HyperFrames' browser cache lives beside it, also for a page of a collection."""
    if project.kind == "hyperframes" and project.cli.name == "hyperframes.mjs" and len(project.cli.parents) > 3:
        return project.cli.parents[3]
    return project.folder.parent


def split_engine(engine: str, composition: str) -> tuple[str, str]:
    """(engine, composition) of a composition name that may carry its engine first ("hyperframes:vidu-made/Name",
    the name a made HyperFrames piece is recorded under): the named engine wins."""
    head, colon, rest = str(composition or "").partition(":")
    if colon and head.strip() in KINDS and rest.strip():
        return head.strip(), rest.strip()
    return engine, str(composition or "")


# ----------------------------------------------------------------------------- compositions
@dataclass
class Composition:
    kind: str
    project: str
    id: str
    width: int
    height: int
    fps: float
    frames: int
    props: dict = field(default_factory=dict)   # name -> default value
    kinds: dict = field(default_factory=dict)   # name -> "text" | "color" | "bool" | "number" | "font" | "font_file"
    source_hash: str = ""

    @property
    def seconds(self) -> float:
        return self.frames / self.fps if self.fps else 0.0

    @property
    def name(self) -> str:
        return f"{self.project}/{self.id}"

    def text_props(self) -> list[str]:
        return [key for key, kind in self.kinds.items() if kind == "text"]

    def as_dict(self) -> dict:
        return {"engine": self.kind, "project": self.project, "id": self.id, "width": self.width,
                "height": self.height, "fps": self.fps, "frames": self.frames, "seconds": round(self.seconds, 3),
                "props": dict(self.props), "kinds": dict(self.kinds)}


def prop_kind(name: str, value) -> str:
    if name == "fontFile":
        return "font_file"
    if name in ("fontFamily", "font"):
        return "font"
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str) and _COLOUR.fullmatch(value):
        return "color"
    return "text"


_PAIR = re.compile(r"""([A-Za-z_$][\w$]*)\s*:\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|true|false|-?\d+(?:\.\d+)?)""")


def _literal_object(body: str) -> dict:
    values = {}
    for key, raw in _PAIR.findall(body):
        if raw in ("true", "false"):
            values[key] = raw == "true"
        elif raw[0] == '"':
            values[key] = json.loads(raw)
        elif raw[0] == "'":
            inner = re.sub(r'(?<!\\)"', '\\"', raw[1:-1].replace("\\'", "'"))
            values[key] = json.loads('"' + inner + '"')
        else:
            values[key] = float(raw) if "." in raw else int(raw)
    return values


def _number(block: str, name: str, default: float) -> float:
    found = re.search(rf"\b{name}\s*=\s*\{{\s*(\d+(?:\.\d+)?)\s*\}}", block)
    return float(found.group(1)) if found else default


def _hash_files(paths) -> str:
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda item: str(item)):
        try:
            digest.update(Path(path).name.encode("utf-8") + b"\0" + Path(path).read_bytes())
        except OSError:
            continue
    return digest.hexdigest()


def scan_remotion(project: EngineProject) -> list[Composition]:
    """The <Composition .../> elements of the project's src/ files, with their literal default props."""
    files = sorted(path for path in (project.folder / "src").rglob("*")
                   if path.suffix in (".ts", ".tsx", ".js", ".jsx") and path.is_file())
    texts = {path: path.read_text(encoding="utf-8", errors="replace") for path in files}
    source_hash = _hash_files(files)
    found = []
    for text in texts.values():
        for block in re.findall(r"<Composition\b(.*?)/>", text, flags=re.S):
            name = re.search(r"""\bid\s*=\s*(?:"([^"]+)"|'([^']+)'|\{\s*["']([^"']+)["']\s*\})""", block)
            if not name:
                continue
            props: dict = {}
            inline = re.search(r"defaultProps\s*=\s*\{\{(.*?)\}\}", block, flags=re.S)
            named = re.search(r"defaultProps\s*=\s*\{\s*([A-Za-z_$][\w$]*)\s*\}", block)
            if inline:
                props = _literal_object(inline.group(1))
            elif named:
                for other in texts.values():
                    body = re.search(rf"\bconst\s+{re.escape(named.group(1))}\b[^=]*=\s*\{{(.*?)\}}\s*;?", other,
                                     flags=re.S)
                    if body:
                        props = _literal_object(body.group(1))
                        break
            identifier = next(item for item in name.groups() if item)
            found.append(Composition("remotion", project.name, identifier, int(_number(block, "width", 1920)),
                                     int(_number(block, "height", 1080)), _number(block, "fps", 30.0),
                                     int(_number(block, "durationInFrames", 90)), props,
                                     {key: prop_kind(key, value) for key, value in props.items()}, source_hash))
    return found


def _attribute(tag: str, name: str) -> str:
    found = re.search(rf"""\b{re.escape(name)}\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag, flags=re.S)
    if not found:
        return ""
    return html.unescape(found.group(1) if found.group(1) is not None else found.group(2))


_HF_KINDS = {"color": "color", "boolean": "bool", "number": "number", "font": "font"}


def scan_hyperframes(project: EngineProject) -> list[Composition]:
    """The project's index.html as one composition named after its folder (a collection's page: the project is the
    collection, the composition the page's folder); its settings come from data-composition-variables."""
    page = project.folder / "index.html"
    text = page.read_text(encoding="utf-8", errors="replace")
    root = re.search(r"<[a-zA-Z][^>]*\bdata-composition-id\s*=[^>]*>", text, flags=re.S)
    if not root:
        return []
    tag = root.group(0)
    holder = re.search(r"<[a-zA-Z][^>]*\bdata-composition-variables\s*=[^>]*>", text, flags=re.S)
    props, kinds = {}, {}
    if holder:
        try:
            variables = json.loads(_attribute(holder.group(0), "data-composition-variables") or "[]")
        except ValueError:
            variables = []
        for item in variables if isinstance(variables, list) else []:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                props[item["id"]] = item.get("default", "")
                kinds[item["id"]] = _HF_KINDS.get(str(item.get("type")), prop_kind(item["id"], item.get("default")))
    fps = float(_attribute(tag, "data-fps") or 30)
    seconds = float(_attribute(tag, "data-duration") or 0)
    files = [path for path in project.folder.rglob("*") if path.is_file() and path.suffix in (".html", ".css", ".js")
             and not JOB_SKIP.intersection(part for part in path.relative_to(project.folder).parts)]
    return [Composition("hyperframes", project.name, project.folder.name,
                        int(float(_attribute(tag, "data-width") or 1920)),
                        int(float(_attribute(tag, "data-height") or 1080)), fps, int(round(seconds * fps)), props,
                        kinds, _hash_files(files))]


def scan(project: EngineProject) -> list[Composition]:
    return scan_remotion(project) if project.kind == "remotion" else scan_hyperframes(project)


# ----------------------------------------------------------------------------- one request
@dataclass
class RenderRequest:
    kind: str
    composition: Composition
    props: dict
    width: int
    height: int
    fps: str            # "30" or "30000/1001"
    frames: int         # At the sequence's rate
    font: str           # A Cutroom font family ("" = none)
    font_props: list    # The settings the font is for (HyperFrames)
    key: str
    output: Path
    notes: list = field(default_factory=list)

    @property
    def fps_value(self) -> float:
        top, _, bottom = self.fps.partition("/")
        return float(top) / float(bottom or 1)

    @property
    def duration_ms(self) -> int:
        return int(round(self.frames * 1000 / self.fps_value))


def _rate_text(fps) -> str:
    from frame_rate import canonical_rate
    return str(canonical_rate(fps))


def check_props(composition: Composition, props) -> dict:
    """The composition's defaults with ``props`` over them; ValueError in plain words for an unknown setting or a
    wrong value."""
    if props is None:
        props = {}
    if not isinstance(props, dict):
        raise EngineError("props is a set of named values, such as {\"title\": \"...\"}.")
    unknown = sorted(set(props) - set(composition.props))
    if unknown:
        names = ", ".join(composition.props) or "none"
        raise EngineError(f"{composition.id} has no setting {', '.join(unknown)}. Its settings: {names}.")
    merged = dict(composition.props)
    for key, value in props.items():
        kind = composition.kinds.get(key, "text")
        if kind == "color" and not (isinstance(value, str) and _COLOUR.fullmatch(value)):
            raise EngineError(f"{key} is a colour such as #1e9e6a.")
        if kind == "bool" and not isinstance(value, bool):
            raise EngineError(f"{key} is true or false.")
        if kind == "number" and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise EngineError(f"{key} is a number.")
        if kind in ("text", "font", "font_file"):
            if not isinstance(value, str):
                raise EngineError(f"{key} is words (text).")
            if len(value) > MAX_TEXT:
                raise EngineError(f"{key} is too long: at most {MAX_TEXT} letters.")
            if any(ord(letter) < 32 and letter != "\n" for letter in value):
                raise EngineError(f"{key} has a control character.")
        merged[key] = value
    return merged


def choose_font(composition: Composition, props: dict, font: str) -> tuple[str, list[str]]:
    """(the Cutroom font family, the text settings it is for). A chosen ``font`` is for every text setting; with
    none, Urdu settings get Noto Nastaliq Urdu (fonts.default_family) and the rest keep the composition's font."""
    import fonts
    texts = [key for key in composition.text_props() if isinstance(props.get(key), str)]
    if font:
        if font not in fonts.BUNDLED:
            raise EngineError(f"Choose one of Cutroom's fonts: {', '.join(sorted(fonts.BUNDLED))}.")
        return font, texts
    urdu = [key for key in texts if fonts.is_urdu(props[key])]
    return (fonts.URDU_FONT, urdu) if urdu else ("", [])


def content_key(project_version: str, composition: Composition, props: dict, width: int, height: int, fps: str,
                frames: int, font: str) -> str:
    payload = json.dumps({"engine": composition.kind, "version": project_version, "project": composition.project,
                          "composition": composition.id, "source": composition.source_hash, "props": props,
                          "size": [width, height], "fps": fps, "frames": frames, "font": font,
                          "writer": WRITER_VERSION}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-")[:40] or "motion"


# ----------------------------------------------------------------------------- runners
class BaseRunner:
    """What every runner shares: finding a composition, checking a request, the content key and the cache. A
    subclass gives projects() and produce(request, progress, cancel_event)."""

    def __init__(self, output_dir=None):
        self.output_dir = Path(output_dir) if output_dir else Path(tempfile.gettempdir()) / "cutroom-engine-renders"

    # Subclasses
    def projects(self) -> list[EngineProject]:
        raise NotImplementedError

    def compositions(self, kind: str = "") -> list[Composition]:
        return [item for project in self.projects() if not kind or project.kind == kind for item in scan(project)]

    def produce(self, request: RenderRequest, progress, cancel_event) -> None:
        raise NotImplementedError

    def output_ok(self, request: RenderRequest, path: Path) -> str:
        """"" when ``path`` is a good render of ``request``, else why not."""
        return "" if path.is_file() and path.stat().st_size > 0 else "the engine made no file"

    # Shared
    def find(self, kind: str, name: str) -> tuple[EngineProject, Composition]:
        if kind not in KINDS:
            raise EngineError(f"engine is one of: {', '.join(KINDS)}.")
        projects = [project for project in self.projects() if project.kind == kind]
        if not projects:
            raise EngineError(f"{TITLES[kind]} was not found. " + NO_ENGINE)
        wanted_project, _, wanted = name.rpartition("/") if "/" in name else ("", "", name)
        for project in projects:
            if wanted_project and project.name != wanted_project:
                continue
            for composition in scan(project):
                if composition.id == wanted:
                    return project, composition
        known = ", ".join(item.name for project in projects for item in scan(project)) or "none"
        raise EngineError(f"{TITLES[kind]} has no composition \"{name}\". Its compositions: {known}.")

    def request(self, kind: str, name: str, props, width: int, height: int, fps, font: str = "",
                folder=None) -> tuple[EngineProject, RenderRequest]:
        project, composition = self.find(kind, name)
        merged = check_props(composition, props)
        family, font_props = choose_font(composition, merged, font)
        rate = _rate_text(fps)
        top, _, bottom = rate.partition("/")
        rate_value = float(top) / float(bottom or 1)
        frames = max(1, int(round(composition.seconds * rate_value))) if composition.seconds else 1
        if not (16 <= int(width) <= 7680 and 16 <= int(height) <= 7680):
            raise EngineError("The sequence size must be between 16 and 7680 pixels.")
        key = content_key(project.version, composition, merged, int(width), int(height), rate, frames, family)
        target = Path(folder) if folder else self.output_dir
        output = target / f"{_safe(composition.id)}-{key[:16]}.mov"
        return project, RenderRequest(kind, composition, merged, int(width), int(height), rate, frames, family,
                                      font_props, key, output)

    def render(self, request: RenderRequest, project: EngineProject | None = None, progress=None,
               cancel_event=None) -> dict:
        """Render ``request`` (or reuse the file the same request made), checked; its facts as a dict."""
        started = time.monotonic()
        cached = request.output.is_file() and not self.output_ok(request, request.output)
        if not cached:
            request.output.parent.mkdir(parents=True, exist_ok=True)
            with _RENDER_LOCK:  # One render at a time: two browsers at once ran out of memory on the old laptop.
                self.produce(request, progress, cancel_event)
            problem = self.output_ok(request, request.output)
            if problem:
                raise EngineError(f"The {TITLES[request.kind]} render is not usable: {problem}.")
        if progress:
            progress(1.0, "Done")
        composition = request.composition
        return {"path": str(request.output), "width": request.width, "height": request.height,
                "fps": request.fps_value, "frames": request.frames, "duration_ms": request.duration_ms,
                "engine": request.kind, "version": project.version if project else "",
                "composition": composition.id, "project": composition.project, "key": request.key,
                "cached": cached, "render_seconds": round(time.monotonic() - started, 1),
                "props": dict(request.props), "font": request.font, "notes": list(request.notes)}


class FakeRunner(BaseRunner):
    """A runner with no Node and no engine (tests and engine.render_layer's example): one Remotion lower third and
    one HyperFrames lower third, and a "render" that writes a small stand-in file named by the content key (so the
    same example run twice places the same file). ``fail``: the error produce() raises."""

    COMPOSITIONS = (
        Composition("remotion", "lower-third", "LowerThird", 1920, 1080, 30.0, 90,
                    {"title": "Haider Ali", "subtitle": "Editor, Cutroom Local", "accent": "#ff7a1a",
                     "opaqueBackground": False},
                    {"title": "text", "subtitle": "text", "accent": "color", "opaqueBackground": "bool"}, "fake"),
        Composition("hyperframes", "lower-third", "lower-third", 1920, 1080, 30.0, 90,
                    {"title": "Haider Ali", "subtitle": "Editor, Cutroom Local", "accent": "#ff7a1a"},
                    {"title": "text", "subtitle": "text", "accent": "color"}, "fake"),
    )

    def __init__(self, output_dir, *, fail: str = ""):
        super().__init__(output_dir)
        self.fail = fail
        self.renders: list[RenderRequest] = []

    def projects(self) -> list[EngineProject]:
        return [EngineProject(kind, "lower-third", self.output_dir, self.output_dir / "fake-cli", "0.0-fake")
                for kind in KINDS]

    def compositions(self, kind: str = "") -> list[Composition]:
        return [item for item in self.COMPOSITIONS if not kind or item.kind == kind]

    def find(self, kind: str, name: str):
        if kind not in KINDS:
            raise EngineError(f"engine is one of: {', '.join(KINDS)}.")
        wanted = name.rpartition("/")[2]
        for composition in self.compositions(kind):
            if composition.id == wanted:
                return next(item for item in self.projects() if item.kind == kind), composition
        raise EngineError(f"{TITLES[kind]} has no composition \"{name}\".")

    def produce(self, request: RenderRequest, progress, cancel_event) -> None:
        if self.fail:
            raise EngineError(self.fail)
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled("The render was cancelled.")
        self.renders.append(request)
        if progress:
            progress(0.5, "Rendered 45/90")
        request.output.write_bytes(b"Cutroom fake engine render " + request.key.encode("ascii") + b"\n")


class EngineRunner(BaseRunner):
    """The real runner: engines in ``folders``, run with ``node``."""

    def __init__(self, folders, *, node: str | None = None, output_dir=None, timeout_s: float | None = None,
                 popen=None, probe=None):
        super().__init__(output_dir)
        self.folders = [Path(item) for item in folders]
        self.node = node
        self.timeout_s = timeout_s
        self._popen = popen
        self._probe = probe
        self.last_log: list[str] = []

    @classmethod
    def from_settings(cls, data_dir=None, *, output_dir=None, environ=None) -> "EngineRunner":
        settings = load_settings(data_dir)
        return cls(default_folders(data_dir, environ), node=find_node(settings["node"], environ),
                   output_dir=output_dir)

    def projects(self) -> list[EngineProject]:
        return find_projects(self.folders)

    # -- the command line
    def command(self, project: EngineProject, request: RenderRequest, part: Path, job: Path) -> list[str]:
        node = self.node or find_node()
        if not node:
            raise EngineError(NO_NODE)
        if request.kind == "remotion":
            return [node, str(project.cli), "render", str(project.entry), request.composition.id, str(part),
                    f"--props={job / 'props.json'}", "--codec=prores", "--prores-profile=4444",
                    "--pixel-format=yuva444p10le", "--image-format=png", f"--width={request.width}",
                    f"--height={request.height}", f"--fps={round(request.fps_value, 6):g}",
                    f"--duration={request.frames}", "--concurrency=1", "--overwrite"]
        return [node, str(project.cli), "render", str(job), "--format", "mov", "--output", str(part),
                "--fps", request.fps, "--workers", "1", "--no-browser-gpu", "--variables-file",
                str(job / "variables.json")]

    def environment(self, project: EngineProject) -> dict:
        environ = dict(os.environ)
        environ.update(QUIET_ENVIRONMENT)
        environ.pop("REMOTION_LICENSE_KEY", None)  # A key would turn Remotion's telemetry on.
        if project.kind == "hyperframes":
            environ["HYPERFRAMES_CACHE_DIR"] = str(engine_root(project) / "cache")
            try:
                from media_engine import discover_tools
                ffmpeg, ffprobe = discover_tools()
                environ["HYPERFRAMES_FFMPEG_PATH"], environ["HYPERFRAMES_FFPROBE_PATH"] = ffmpeg, ffprobe
            except Exception:  # noqa: BLE001 - HyperFrames then finds FFmpeg on the PATH itself
                pass
        return environ

    # -- the job folder
    def write_job(self, project: EngineProject, request: RenderRequest, job: Path) -> None:
        if job.exists():
            shutil.rmtree(job, ignore_errors=True)
        job.mkdir(parents=True, exist_ok=True)
        props = dict(request.props)
        if request.kind == "remotion":
            self._remotion_font(project, request, props)
            (job / "props.json").write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
            return
        shutil.copytree(project.folder, job, dirs_exist_ok=True,
                        ignore=lambda _folder, names: [name for name in names if name in JOB_SKIP])
        if (project.folder.parent / COLLECTION_INDEX).is_file():  # A collection's page: its shared files beside it.
            for name in COLLECTION_SHARED:
                shared = project.folder.parent / name
                if shared.is_dir() and not (job / name).exists():
                    shutil.copytree(shared, job / name)
        page = job / "index.html"
        page.write_text(hyperframes_page(page.read_text(encoding="utf-8"), request, job), encoding="utf-8")
        (job / "variables.json").write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")

    def _remotion_font(self, project: EngineProject, request: RenderRequest, props: dict) -> None:
        import fonts
        kinds = request.composition.kinds
        if not request.font:
            return
        if "fontFamily" not in kinds and "font" not in kinds:
            request.notes.append(f"{request.composition.id} has no font setting, so it keeps its own font (Urdu "
                                 "still runs right to left). Add fontFamily / fontFile to the composition for "
                                 f"{request.font}.")
            return
        props["fontFamily" if "fontFamily" in kinds else "font"] = request.font
        if "fontFile" in kinds:
            source = fonts.font_files(family=request.font)[0]
            target = project.folder / "public" / "cutroom-fonts" / source.name
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.is_file() or target.stat().st_size != source.stat().st_size:
                shutil.copy2(source, target)
            props["fontFile"] = f"cutroom-fonts/{source.name}"

    # -- running
    def produce(self, request: RenderRequest, progress, cancel_event) -> None:
        project = next((item for item in self.projects() if item.kind == request.kind
                        and item.name == request.composition.project
                        and (item.kind != "hyperframes" or item.folder.name == request.composition.id)), None)
        if project is None:
            raise EngineError(NO_ENGINE)
        jobs = request.output.parent / ".engine-jobs"
        job = jobs / request.key[:16]
        part = request.output.with_name(f"{request.output.stem}.part.mov")
        timeout = self.timeout_s or max(MIN_TIMEOUT_S, SECONDS_PER_SECOND * request.duration_ms / 1000)
        try:
            self.write_job(project, request, job)
            command = self.command(project, request, part, job)
            limit = timeout
            for attempt in (1, 2):
                part.unlink(missing_ok=True)
                try:
                    code, lines = run_process(command, cwd=project.folder, env=self.environment(project),
                                              timeout_s=limit, cancel_event=cancel_event, progress=progress,
                                              popen=self._popen, kind=request.kind)
                except TimedOut:
                    if attempt == 2:
                        raise TimedOut(f"The render took longer than {timeout:g} seconds, and {limit:g} seconds on a "
                                       "second try; it was stopped.") from None
                    limit = timeout * SLOW_RETRY_FACTOR  # A busy PC: once more, with more time.
                    continue
                self.last_log = lines
                text = "\n".join(lines)
                if code == 0 and part.is_file():
                    problem = self.output_ok(request, part)
                    if not problem:
                        os.replace(part, request.output)
                        return
                    raise EngineError(f"The {TITLES[request.kind]} render is not usable: {problem}.")
                if attempt == 1 and any(marker in text for marker in TRANSIENT):
                    if cancel_event is not None and cancel_event.wait(RETRY_WAIT_S):
                        raise Cancelled("The render was cancelled.")
                    continue
                tail = " | ".join(line for line in lines[-6:] if line.strip())
                raise EngineError(f"{TITLES[request.kind]} stopped (exit code {code}): {tail or 'no message'}")
        finally:
            part.unlink(missing_ok=True)
            shutil.rmtree(job, ignore_errors=True)
            try:
                jobs.rmdir()  # Only when no other job is in it.
            except OSError:
                pass

    def output_ok(self, request: RenderRequest, path: Path) -> str:
        if not path.is_file() or path.stat().st_size == 0:
            return "the engine made no file"
        facts = (self._probe or probe_output)(path)
        if facts.get("codec") != "prores":
            return f"it is {facts.get('codec') or 'not a video'}, not ProRes"
        if "a" not in str(facts.get("pix_fmt", "")).replace("yuv", "").replace("le", ""):
            return "it has no alpha (transparency)"
        if (facts.get("width"), facts.get("height")) != (request.width, request.height):
            return f"it is {facts.get('width')}x{facts.get('height')}, not {request.width}x{request.height}"
        frames = int(facts.get("frames") or 0)
        if abs(frames - request.frames) > 1:
            return f"it has {frames} frames, not {request.frames}"
        return ""


def hyperframes_page(text: str, request: RenderRequest, job: Path) -> str:
    """The job copy of a HyperFrames page: refused when a script on it loads or uses GSAP; the root's size set to
    the sequence's;
    the chosen font as an @font-face (its file copied into the job) for the settings it is for, with
    "unicode-bidi: plaintext" on Urdu ones."""
    import fonts
    code = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    scripts = " ".join(re.findall(r"<script\b.*?(?:</script>|/>)", code, flags=re.S | re.I))
    if re.search(r"gsap", scripts, flags=re.I):
        raise EngineError("This HyperFrames composition uses GSAP, whose licence Cutroom cannot follow. Use a "
                          "composition with CSS animation only.")
    width, height = request.width, request.height

    def resize(match):
        tag = match.group(0)
        tag = re.sub(r"""\bdata-width\s*=\s*(["'])[^"']*\1""", f'data-width="{width}"', tag)
        return re.sub(r"""\bdata-height\s*=\s*(["'])[^"']*\1""", f'data-height="{height}"', tag)

    text = re.sub(r"<[a-zA-Z][^>]*\bdata-composition-id\s*=[^>]*>", resize, text, count=1, flags=re.S)
    text = re.sub(r"""(<meta\s+name=["']viewport["']\s+content=["'])[^"']*""",
                  lambda found: f"{found.group(1)}width={width}, height={height}", text, count=1)
    rules = [f"html, body, [data-composition-id] {{ width: {width}px !important; height: {height}px !important; }}"]
    if request.font and request.font_props:
        source = fonts.font_files(family=request.font)[0]
        (job / "cutroom-fonts").mkdir(exist_ok=True)
        shutil.copy2(source, job / "cutroom-fonts" / source.name)
        rules.append(f'@font-face {{ font-family: "Cutroom {request.font}"; src: url("cutroom-fonts/{source.name}"); '
                     "font-display: block; }")
        for key in request.font_props:
            selector = f'[data-var-text="{key}"]'
            urdu = fonts.is_urdu(str(request.props.get(key, "")))
            rules.append(f'{selector} {{ font-family: "Cutroom {request.font}", sans-serif !important;'
                         + (" unicode-bidi: plaintext; line-height: 1.6;" if urdu else "") + " }")
    style = "<style>/* Cutroom job settings */\n" + "\n".join(rules) + "\n</style>"
    return text.replace("</head>", style + "\n</head>", 1) if "</head>" in text else style + text


def probe_output(path) -> dict:
    """{"codec", "pix_fmt", "width", "height", "frames"} of a render's video stream, read with ffprobe."""
    from media_engine import discover_tools
    _ffmpeg, ffprobe = discover_tools()
    import proc_guard
    result = proc_guard.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                             "stream=codec_name,pix_fmt,width,height,nb_read_packets", "-of", "json", str(path)],
                            capture_output=True, text=True, timeout=120,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        stream = json.loads(result.stdout or "{}").get("streams", [{}])[0]
    except (ValueError, IndexError):
        return {}
    return {"codec": stream.get("codec_name", ""), "pix_fmt": stream.get("pix_fmt", ""),
            "width": stream.get("width"), "height": stream.get("height"),
            "frames": int(stream.get("nb_read_packets") or 0)}


def parse_progress(line: str, kind: str = "remotion") -> float | None:
    """A fraction 0..1 from one line of the engine's output, or None. Remotion: "Bundling 40%" (0-10 %),
    "Rendered 12/90" (10-90 %), "Encoded 30/90" (90-100 %); otherwise a "12/90" or a "40%"."""
    line = _ANSI.sub("", line)
    found = _RENDERED.search(line)
    if found and int(found.group(2)):
        return 0.1 + 0.8 * int(found.group(1)) / int(found.group(2))
    found = _ENCODED.search(line)
    if found and int(found.group(2)):
        return 0.9 + 0.1 * int(found.group(1)) / int(found.group(2))
    if kind == "remotion" and "Bundling" in line:
        found = _PERCENT.search(line)
        return 0.1 * min(100.0, float(found.group(1))) / 100 if found else None
    found = _PERCENT.search(line)
    if kind == "hyperframes" and found:  # "51%  Streaming frame 42/90": its own share of the whole job.
        return min(100.0, float(found.group(1))) / 100
    found = _FRACTION.search(line)
    if found and int(found.group(2)) and int(found.group(1)) <= int(found.group(2)):
        return int(found.group(1)) / int(found.group(2))
    found = _PERCENT.search(line)
    return min(100.0, float(found.group(1))) / 100 if found else None


def kill_tree(process) -> None:
    """End ``process`` and every process it started (the engine's browser outlives its parent)."""
    if os.name == "nt":
        import proc_guard
        proc_guard.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        process.kill()
    except OSError:
        pass


def run_process(command, *, cwd, env, timeout_s: float, cancel_event=None, progress=None, popen=None,
                kind: str = "") -> tuple[int, list[str]]:
    """Run an engine; (exit code, its output lines). Progress from its lines; Cancelled when ``cancel_event`` is
    set; EngineError after ``timeout_s`` seconds - in both cases the whole process tree is ended first."""
    import proc_guard
    kind = kind or ("remotion" if any("remotion" in str(part) for part in command[:2]) else "hyperframes")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    start = popen or proc_guard.popen
    process = start(command, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, creationflags=flags)
    lines: list[str] = []

    def read():
        for raw in iter(process.stdout.readline, b""):
            for piece in raw.decode("utf-8", errors="replace").replace("\r", "\n").split("\n"):
                piece = _ANSI.sub("", piece).rstrip()
                if not piece:
                    continue
                lines.append(piece)
                del lines[:-400]
                fraction = parse_progress(piece, kind)
                if progress and fraction is not None:
                    progress(max(0.0, min(0.99, fraction)), piece)

    reader = threading.Thread(target=read, name="engine-output", daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout_s
    try:
        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                kill_tree(process)
                raise Cancelled("The render was cancelled.")
            if time.monotonic() > deadline:
                kill_tree(process)
                raise TimedOut(f"The render took longer than {timeout_s:g} seconds and was stopped.")
            time.sleep(0.1)
    finally:
        reader.join(timeout=5)
        if process.stdout:
            process.stdout.close()
    return process.returncode, lines


# ----------------------------------------------------------------------------- the command (Editor method)
# The window's data folder (its engines.json) and render folder (configure), for an Editor that has none of its own:
# the private copies Vidu checks its plan on (17 Nov 2026: every b1v03 piece failed there with "Remotion was not
# found" while the window had Remotion).
WINDOW = {"data_dir": None, "folder": None}


def configure(data_dir=None, folder=None) -> None:
    """Set the window's engine settings (main_window): ``data_dir`` holds engines.json, ``folder`` the renders."""
    WINDOW.update(data_dir=data_dir, folder=folder)


def render_engine_layer(self, engine: str = "remotion", composition: str = "", props: dict | None = None,
                        start_ms: int = 0, font: str = "", behind_speaker: bool = False,
                        record: dict | None = None, grow: float = 1.0) -> dict:
    """engine.render_layer: render ``composition`` of ``engine`` with ``props`` at the sequence's size and frame
    rate to a transparent video (or reuse the same render), then ONE undo that adds it to the Media Bin and places
    it at ``start_ms`` on a new "Motion graphics" video track on top, sound off. A composition named with its engine
    first ("hyperframes:vidu-made/Name", split_engine) is rendered with that engine. ``grow`` (1-2) makes the placed
    clip that much larger around the piece's own place (props x, y; the middle when they are not given)."""
    from project import MAX_TIME_MS, Clip, Source, Track, new_id, normalized_path
    if not isinstance(start_ms, int) or isinstance(start_ms, bool) or not 0 <= start_ms <= MAX_TIME_MS:
        raise ValueError("start_ms must be a time on the timeline (0 or more, in milliseconds).")
    if isinstance(grow, bool) or not isinstance(grow, (int, float)) or not 1 <= grow <= MAX_GROW:
        raise ValueError(f"grow must be a number from 1 to {MAX_GROW:g}.")
    around = [min(1.0, max(0.0, float(value))) if isinstance(value, (int, float)) and not isinstance(value, bool)
              else 0.5 for value in ((props or {}).get("x"), (props or {}).get("y"))]
    if not str(composition or "").strip():
        raise ValueError("Name the composition to render (for example LowerThird).")
    engine, composition = split_engine(engine, composition)
    runner =getattr(self, "engine_runner", None) or EngineRunner.from_settings(
        getattr(self, "engine_data_dir", None) or WINDOW["data_dir"])
    project_facts = self.project
    found, request = runner.request(engine, composition.strip(), props, project_facts.width, project_facts.height,
                                    project_facts.fps, font, getattr(self, "engine_folder", None) or WINDOW["folder"])
    made = runner.render(request, found, progress=getattr(self, "engine_progress", None),
                         cancel_event=getattr(self, "engine_cancel", None))
    path = str(Path(made["path"]).resolve(strict=False))
    length = int(made["duration_ms"])
    words = next((str(made["props"][key]) for key in request.composition.text_props()
                  if str(made["props"].get(key, "")).strip()), "")
    name = f"Motion ({TITLES[engine]}): {request.composition.id}" + (f" - {words}" if words else "")

    def change(project) -> dict:
        source = next((item for item in project.sources
                       if item.path and normalized_path(item.path) == normalized_path(path)), None)
        if source is None:
            source = Source(new_id(), path, name[:120], "Video", length, True, False, made["width"], made["height"],
                            float(made["fps"]))
            project.sources.append(source)
        taken = {track.name for track in project.tracks}
        number, title = 1, TRACK_NAME
        while title in taken:
            number += 1
            title = f"{TRACK_NAME} {number}"
        track = Track(new_id(), title, "Video")
        videos = [index for index, item in enumerate(project.tracks) if item.kind == "Video"]
        at = (videos[-1] + 1) if videos else 0
        if behind_speaker:  # Right above the speaker's picture, so the captions and other graphics stay on top.
            speaking = {clip.track_id for clip in project.clips if not clip.is_group and clip.start_ms <= start_ms
                        < clip.end_ms and project.source(clip.source_id).media_type == "Video"}
            from text_behind import TRACK_NAME as CUTOUT
            pictures = [index for index in videos if project.tracks[index].id in speaking
                        and not project.tracks[index].name.startswith((TRACK_NAME, CUTOUT))]
            if pictures:
                at = max(pictures) + 1
        project.tracks.insert(at, track)
        clip = Clip(new_id(), source.id, track.id, start_ms, 0, length)
        clip.sound = False
        clip.label = name[:80]
        if grow != 1:
            from effects import new_effect
            larger = new_effect("transform")
            larger.params.update(scale=round(float(grow), 4), anchor_x=round(around[0], 4),
                                 anchor_y=round(around[1], 4))
            clip.effects.append(larger)
        project.clips.append(clip)
        return {"source_id": source.id, "clip_id": clip.id, "track_id": track.id}

    if not behind_speaker:
        placed = self._change(change)
    else:
        # The speaker's cut-out (person mask) right above the render, in the same undo step: the piece sits behind
        # the head, as in the owner's approved b1v03 edit (17 Nov 2026). No speaker under it, or no mask: the piece
        # stays in front.
        import command_layer
        with command_layer.group(self, f"{name[:60]} behind the speaker"):
            placed = self._change(change)
            try:
                placed["cutout_clip_id"] = self.put_title_behind_subject(placed["clip_id"], None, record)
            except ValueError:
                pass
    return {**placed, "path": path, "seconds": round(length / 1000, 3), "engine": engine,
            "composition": request.composition.id, "cached": made["cached"], "render_seconds": made["render_seconds"],
            "font": made["font"], "notes": made["notes"]}


METHODS = {"render_engine_layer": render_engine_layer}


def attach(editor_class) -> None:
    """Give the Editor engine.render_layer, with ``engine_runner`` (None: EngineRunner.from_settings), and
    ``engine_folder`` / ``engine_data_dir`` / ``engine_progress`` / ``engine_cancel`` (None until the window sets
    them)."""
    for attribute in ("engine_runner", "engine_folder", "engine_data_dir", "engine_progress", "engine_cancel"):
        if attribute not in editor_class.__dict__:
            setattr(editor_class, attribute, None)
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


def fixture_runner(folder) -> FakeRunner:
    """engine.render_layer's example: a FakeRunner writing into ``folder``."""
    return FakeRunner(folder)


__all__ = ["BaseRunner", "COLLECTION_INDEX", "Cancelled", "Composition", "EngineError", "EngineProject",
           "EngineRunner", "FakeRunner", "KINDS", "LICENCES", "RenderRequest", "TRACK_NAME", "WINDOW", "attach",
           "check_props", "choose_font", "configure",
           "content_key", "default_folders", "engine_root", "find_node", "find_projects", "fixture_runner",
           "hyperframes_page", "kill_tree", "load_settings", "parse_progress", "probe_output", "render_engine_layer",
           "run_process", "save_settings", "scan", "scan_hyperframes", "scan_remotion", "split_engine"]
