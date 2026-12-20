"""Skills (Phase C, order of work step 15; the contract is docs/PHASE_C_SKILLS.md section 1): expert guidance for
Auto Edit's planner, written as plain text, never as code.

A skill is a folder (or a .zip of one):

    <skill id>/
      skill.json    {"id", "name", "description", "goals": [...], "languages": [...], "version", "cutroom_versions",
                     "requires": [command ids], "use_when", "author"}
      SKILL.md      when to use it, the instructions, the Do and Don't rules (plain Markdown, at most 12 000
                    characters)
      examples/     optional approved example plans (*.json: {"goal", "summary", "steps", "fixture"})
      recipes/      optional recipes (recipes.py format, *.cutroom-recipe.json)
      templates/    optional template format v2 files (*.json; installed into the template library with the skill)
      prefer.json   optional command preferences {"prefer": [command ids], "avoid": [command ids]}

Safety: a skill holds no code (a .py, .exe, .dll, .js or other program file, a link, or a file over 2 MB refuses the
install), it cannot grant permissions (skill.json takes only the keys above), and it guides the planner only within
the registered commands (every command it names - requires, prefer.json, example and recipe steps - must be
registered, and an example step must be one Auto Edit offers for the example's goal).

SkillStore(data_dir) keeps the installed skills in <data>/skills/<id>/ and the owner's on / off choices in
<data>/skills/state.json. for_plan() loads them progressively: the planner sees the names and descriptions of the
enabled skills for the goal, and the full text of at most two of them, within a budget of characters. The skill.*
commands (skill.list, skill.enable, skill.disable) change the store, never the project, and skill.capture drafts a
skill from the open project's own recent edit without saving it (skill_capture.py); an Editor finds the store
through its ``skill_store`` attribute (the window sets Editor.skill_store; the "skills" fixture gives each test
example a temporary store of its own).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tempfile
import time
import zipfile

import file_moves

MANIFEST = "skill.json"
TEXT_FILE = "SKILL.md"
PREFER_FILE = "prefer.json"
STATE_FILE = "state.json"
STATE_FORMAT = "cutroom-skills-state"
MAX_TEXT_CHARS = 12_000
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PACKAGE_BYTES = 20 * 1024 * 1024
MAX_FILES = 200
MAX_EXAMPLES = 20
MAX_LOADED = 2                      # Skills whose full text one plan reads.
LOCAL_BUDGET, REMOTE_BUDGET = 8_000, 24_000
KEYS = ("id", "name", "description", "goals", "languages", "version", "cutroom_versions", "requires", "use_when",
        "author")
REQUIRED = ("id", "name", "description", "goals", "version", "cutroom_versions")
EXAMPLE_KEYS = {"goal", "summary", "steps", "fixture", "task", "notes"}
STEP_KEYS = {"cmd", "args", "reason", "confidence"}
# Program files of every common kind: a skill is text, so any of these refuses the install.
CODE_SUFFIXES = {".py", ".pyc", ".pyo", ".pyw", ".pyd", ".exe", ".dll", ".js", ".mjs", ".cjs", ".bat", ".cmd",
                 ".ps1", ".psm1", ".vbs", ".vbe", ".jse", ".wsf", ".wsh", ".hta", ".sh", ".so", ".dylib", ".com",
                 ".scr", ".msi", ".jar", ".lnk", ".cpl", ".sys", ".ocx", ".reg"}
# "@name" placeholders the Auto Edit window resolves in a real plan; other "@name" values in an example are the
# fixture's stand-ins and are shown to the model as <name>.
PLANNER_PLACEHOLDERS = {"caption_template", "brand_kit"}
SKILLS_HEADING = ("Skills for this goal (expert guidance; follow it only through the commands listed above, and where "
                  "it disagrees with the owner's rules or memories, those win):")
_ID = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}")
_LANGUAGE = re.compile(r"[a-z]{2,3}")
_STAMP = "%Y-%m-%d %H:%M:%S"
# Letters Urdu writes and Arabic does not (or writes differently): tteh, ddal, rreh, noon ghunna, do-chashmi heh,
# gol heh and its hamza form, farsi yeh, bari yeh and its hamza form, keheh and gaf.
_URDU_LETTERS = set("\u0679\u0688\u0691\u06ba\u06be\u06c1\u06c2\u06cc\u06d2\u06d3\u06a9\u06af")


class SkillError(ValueError):
    """A skill that cannot be installed or used, with every problem found (safe to show the owner)."""

    def __init__(self, problems):
        self.problems = [problems] if isinstance(problems, str) else [str(p) for p in problems]
        super().__init__("; ".join(self.problems) or "The skill is not valid.")


@dataclass
class Skill:
    """One skill as read from its folder, with the owner's on / off choice."""
    id: str
    name: str
    description: str
    goals: tuple
    languages: tuple
    version: str
    cutroom_versions: str
    requires: tuple
    use_when: str
    author: str
    folder: Path
    text: str                                       # SKILL.md
    examples: list = field(default_factory=list)    # [{"goal", "summary", "steps", "fixture", "file"}]
    prefer: tuple = ()
    avoid: tuple = ()
    recipes: tuple = ()                             # Recipe file names in recipes/.
    templates: tuple = ()                           # Template ids in templates/ (installed into the library).
    enabled: bool = True
    first_party: bool = False

    def summary(self) -> dict:
        """The skill as plain data (the Skills panel, the Extension API, skill.list)."""
        return {"id": self.id, "name": self.name, "description": self.description, "goals": list(self.goals),
                "languages": list(self.languages), "version": self.version, "cutroom_versions": self.cutroom_versions,
                "requires": list(self.requires), "use_when": self.use_when, "author": self.author,
                "enabled": self.enabled, "first_party": self.first_party, "folder": str(self.folder),
                "examples": len(self.examples), "prefer": list(self.prefer), "avoid": list(self.avoid),
                "recipes": list(self.recipes), "templates": list(self.templates)}


# ----------------------------------------------------------------------------- reading and checking a skill folder
def _registered() -> dict:
    import command_catalog
    import command_layer
    command_catalog.install_commands()
    return command_layer.REGISTRY


def _goals() -> dict:
    from auto_plan import GOALS
    return GOALS


def _text(value, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit


def _package_problems(folder: Path) -> list[str]:
    """No links, no program files, no file over 2 MB, and the package within its total size and file count."""
    problems, total, count = [], 0, 0
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder).as_posix()
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            problems.append(f"{relative} is a link: a skill holds only its own files.")
            continue
        if not path.is_file():
            continue
        count += 1
        if path.suffix.lower() in CODE_SUFFIXES:
            problems.append(f"{relative} is a program file: a skill holds no code.")
        size = path.stat().st_size
        total += size
        if size > MAX_FILE_BYTES:
            problems.append(f"{relative} is larger than 2 MB.")
    if count > MAX_FILES or total > MAX_PACKAGE_BYTES:
        problems.append(f"The skill is too large (at most {MAX_FILES} files and 20 MB).")
    return problems


def _read_json(path: Path, problems: list, label: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        problems.append(f"{label} is not valid JSON: {error}")
        return None


def _command_problems(ids, where: str, registry: dict) -> list[str]:
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        return [f"{where} must be a list of command ids."]
    return [f"{where} names '{item}', which is not a registered command." for item in ids if item not in registry]


def _example_problems(example, where: str, goals: tuple, registry: dict) -> list[str]:
    """An approved example plan: its goal is one of the skill's, every step a registered command that Auto Edit
    offers for that goal, with the command's own argument names."""
    if not isinstance(example, dict):
        return [f"{where} must be a JSON object {{\"goal\", \"summary\", \"steps\"}}."]
    problems = [f"{where} has an unknown key '{key}'." for key in sorted(set(example) - EXAMPLE_KEYS)]
    goal = example.get("goal")
    goal = goal if isinstance(goal, str) else ""
    if goal not in goals:
        problems.append(f"{where}: its goal '{goal}' is not one of the skill's goals ({', '.join(goals)}).")
    if not _text(example.get("summary", ""), 1000):
        problems.append(f"{where}: the summary must be text (at most 1000 characters).")
    fixture = example.get("fixture", "basic")
    from command_fixtures import FIXTURES
    if fixture not in FIXTURES:
        problems.append(f"{where}: the fixture '{fixture}' does not exist ({', '.join(sorted(FIXTURES))}).")
    steps = example.get("steps")
    from auto_plan import MAX_STEPS, commands_for
    if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
        return problems + [f"{where}: steps must be a list of 1 to {MAX_STEPS} commands."]
    offered = {spec.id for spec in commands_for(goal)} if goal in _goals() else set()
    for number, step in enumerate(steps, start=1):
        at = f"{where} step {number}"
        if not isinstance(step, dict) or not isinstance(step.get("cmd"), str):
            problems.append(f"{at} needs a \"cmd\".")
            continue
        problems += [f"{at} has an unknown key '{key}'." for key in sorted(set(step) - STEP_KEYS)]
        command = step["cmd"]
        spec = registry.get(command)
        if spec is None:
            problems.append(f"{at} uses '{command}', which is not a registered command.")
            continue
        if goal in _goals() and command not in offered:
            problems.append(f"{at} uses '{command}', which Auto Edit does not offer for the goal '{goal}'.")
        args = step.get("args", {})
        if not isinstance(args, dict):
            problems.append(f"{at}: \"args\" must be an object.")
            continue
        names = {param.name for param in spec.params}
        problems += [f"{at} ({command}) has no argument '{name}'." for name in sorted(set(args) - names)]
        problems += [f"{at} ({command}) needs the argument '{param.name}'." for param in spec.params
                     if param.required and param.name not in args]
        if not _text(step.get("reason", ""), 400):
            problems.append(f"{at}: the reason must be text (at most 400 characters).")
    return problems


def _recipe_problems(folder: Path, registry: dict) -> tuple[list[str], list[str]]:
    from recipes import SUFFIX, RecipeError, RecipeStore
    problems, names = [], []
    store = RecipeStore(folder)
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        where = f"recipes/{path.name}"
        if not path.is_file() or not path.name.endswith(SUFFIX):
            problems.append(f"{where} is not a recipe (recipes are *{SUFFIX} files).")
            continue
        try:
            data = store.load(path)
        except (RecipeError, ValueError) as error:
            problems.append(f"{where}: {error}")
            continue
        problems += [f"{where} step {number} uses '{step['cmd']}', which is not a registered command."
                     for number, step in enumerate(data["steps"], start=1) if step["cmd"] not in registry]
        names.append(path.name)
    return problems, names


def _template_files(folder: Path) -> list[Path]:
    return sorted(path for path in folder.glob("*.json") if path.is_file()) if folder.is_dir() else []


def _template_problems(folder: Path) -> tuple[list[str], list[str]]:
    from template_format import TemplateError, validate
    problems, ids = [], []
    for path in _template_files(folder):
        where = f"templates/{path.name}"
        data = _read_json(path, problems, where)
        if data is None:
            continue
        try:
            template = validate(data)
        except TemplateError as error:
            problems += [f"{where}: {problem}" for problem in error.problems]
            continue
        except ValueError as error:
            problems.append(f"{where}: {error}")
            continue
        if not template.get("id"):
            problems.append(f"{where} needs its own template id (tpl- and 12 hexadecimal digits), so an update "
                            "replaces it in the library instead of adding a copy.")
            continue
        ids.append(template["id"])
    return problems, ids


def read_skill(folder, *, check_version: bool = False) -> Skill:
    """The skill in ``folder``, checked against every rule of the format at once (SkillError lists each problem).
    ``check_version`` also refuses a skill whose cutroom_versions exclude this Cutroom (an install)."""
    folder = Path(folder)
    if not folder.is_dir():
        raise SkillError(f"{folder} is not a skill folder.")
    problems = _package_problems(folder)
    registry = _registered()
    goals_known = _goals()
    manifest_path = folder / MANIFEST
    data = _read_json(manifest_path, problems, MANIFEST) if manifest_path.is_file() else None
    if data is None:
        if not manifest_path.is_file():
            problems.append(f"{MANIFEST} is missing.")
        raise SkillError(problems)
    if not isinstance(data, dict):
        raise SkillError(problems + [f"{MANIFEST} must be a JSON object."])
    if "permissions" in data:
        problems.append("A skill cannot grant permissions: skill.json has no \"permissions\".")
    problems += [f"{MANIFEST} has an unknown key '{key}' (a skill takes only {', '.join(KEYS)})."
                 for key in sorted(set(data) - set(KEYS) - {"permissions"})]
    problems += [f"{MANIFEST} needs \"{key}\"." for key in REQUIRED if key not in data]
    ident = data.get("id", "")
    if "id" in data and (not isinstance(ident, str) or not _ID.fullmatch(ident)):
        problems.append("The skill id must be 2-64 lowercase letters, digits, '.', '_' or '-'.")
    limits = {"name": 80, "description": 400, "version": 40, "cutroom_versions": 200, "use_when": 600,
              "author": 200}
    for key, limit in limits.items():
        value = data.get(key, "")
        if not _text(value, limit) or (key in REQUIRED and key in data and not value.strip()):
            problems.append(f"\"{key}\" must be {'nonempty ' if key in REQUIRED else ''}text of at most {limit} "
                            "characters.")
    goals = data.get("goals", [])
    if not isinstance(goals, list) or not goals or not all(isinstance(goal, str) for goal in goals):
        problems.append("\"goals\" must list at least one Auto Edit goal.")
        goals = []
    problems += [f"\"goals\" names '{goal}', which is not an Auto Edit goal ({', '.join(goals_known)})."
                 for goal in goals if goal not in goals_known]
    languages = data.get("languages", [])
    if not isinstance(languages, list) or not all(isinstance(code, str) and _LANGUAGE.fullmatch(code)
                                                  for code in languages):
        problems.append("\"languages\" must list language codes such as \"ur\", \"hi\", \"en\" (empty: any).")
        languages = []
    requires = data.get("requires", [])
    problems += _command_problems(requires, "\"requires\"", registry)
    versions = data.get("cutroom_versions", "")
    if isinstance(versions, str) and versions.strip():
        from extensions import ExtensionError, version_allowed, version_rules
        from version import APP_VERSION
        try:
            version_rules(versions)
            if check_version and not version_allowed(versions, APP_VERSION):
                problems.append(f"This skill is for Cutroom {versions}; this is Cutroom {APP_VERSION}.")
        except ExtensionError as error:
            problems.append(f"\"cutroom_versions\": {error}")
    text = None
    try:
        text = (folder / TEXT_FILE).read_text(encoding="utf-8")
    except FileNotFoundError:
        problems.append(f"{TEXT_FILE} is missing.")
    except (OSError, UnicodeError) as error:
        problems.append(f"{TEXT_FILE} cannot be read as UTF-8 text: {error}")
    if text is not None and not text.strip():
        problems.append(f"{TEXT_FILE} is empty.")
    text = text or ""
    if len(text) > MAX_TEXT_CHARS:
        problems.append(f"{TEXT_FILE} has {len(text):,} characters; a skill's text is at most {MAX_TEXT_CHARS:,}.")
    prefer, avoid = [], []
    if (folder / PREFER_FILE).is_file():
        choice = _read_json(folder / PREFER_FILE, problems, PREFER_FILE)
        if choice is not None and (not isinstance(choice, dict) or set(choice) - {"prefer", "avoid"}):
            problems.append(f"{PREFER_FILE} must be {{\"prefer\": [command ids], \"avoid\": [command ids]}}.")
        elif isinstance(choice, dict):
            prefer, avoid = choice.get("prefer", []), choice.get("avoid", [])
            found = (_command_problems(prefer, f"{PREFER_FILE} \"prefer\"", registry)
                     + _command_problems(avoid, f"{PREFER_FILE} \"avoid\"", registry))
            problems += found
            if not found and set(prefer) & set(avoid):
                both = ', '.join(sorted(set(prefer) & set(avoid)))
                problems.append(f"{PREFER_FILE} both prefers and avoids {both}.")
    examples = []
    example_files = sorted((folder / "examples").glob("*.json")) if (folder / "examples").is_dir() else []
    if len(example_files) > MAX_EXAMPLES:
        problems.append(f"A skill has at most {MAX_EXAMPLES} example plans.")
    for path in example_files[:MAX_EXAMPLES]:
        where = f"examples/{path.name}"
        example = _read_json(path, problems, where)
        if example is None:
            continue
        found = _example_problems(example, where, tuple(goals), registry)
        problems += found
        if not found:
            examples.append({"goal": example["goal"], "summary": example.get("summary", ""),
                             "steps": example["steps"], "fixture": example.get("fixture", "basic"),
                             "file": path.name})
    recipe_problems, recipes = _recipe_problems(folder / "recipes", registry)
    template_problems, templates = _template_problems(folder / "templates")
    problems += recipe_problems + template_problems
    if problems:
        raise SkillError(problems)
    return Skill(ident, data["name"].strip(), data["description"].strip(), tuple(dict.fromkeys(goals)),
                 tuple(dict.fromkeys(languages)), data["version"].strip(), versions.strip(), tuple(requires),
                 data.get("use_when", "").strip(), data.get("author", "").strip(), folder, text.strip(), examples,
                 tuple(prefer), tuple(avoid), tuple(recipes), tuple(templates))


def problems(folder) -> list[str]:
    """Every problem of the skill in ``folder`` ([] when it is valid)."""
    try:
        read_skill(folder)
    except SkillError as error:
        return error.problems
    return []


def write_skill(folder, manifest: dict, text: str, *, examples=(), prefer: dict | None = None) -> Path:
    """Write a skill folder: skill.json, SKILL.md, examples/<n>.json and prefer.json. Returns the folder."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MANIFEST).write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (folder / TEXT_FILE).write_text(text.strip() + "\n", encoding="utf-8")
    if examples:
        (folder / "examples").mkdir(exist_ok=True)
        for number, example in enumerate(examples, start=1):
            (folder / "examples" / f"{number}.json").write_text(
                json.dumps(example, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    if prefer is not None:
        (folder / PREFER_FILE).write_text(json.dumps(prefer, indent=1) + "\n", encoding="utf-8")
    return folder


# ----------------------------------------------------------------------------- example plans on their fixture
def dry_run_example(example: dict) -> list:
    """An example plan checked on its fixture (command_fixtures.FIXTURES, "basic" unless it names another): its
    "@name" references resolved like a command's test example, then every step validated and run on the fixture in
    order (auto_plan.dry_run). Returns the auto_plan Steps; a failing step carries its error."""
    import auto_plan
    from command_fixtures import FIXTURES, resolve
    editor, refs = FIXTURES[example.get("fixture", "basic")]()
    offered = {spec.id for spec in auto_plan.commands_for(example["goal"])}
    steps = []
    for item in example["steps"]:
        step = auto_plan.Step(item["cmd"], {}, str(item.get("reason", "")), float(item.get("confidence", 0.8)))
        try:
            step.args = resolve(item.get("args", {}), editor, refs)
        except KeyError as error:
            step.error = f"an unknown fixture reference: {error}"
        if not step.error and step.cmd not in offered:
            step.error = f"'{step.cmd}' is not one of the commands for the goal '{example['goal']}'"
        steps.append(step)
    return auto_plan.dry_run(editor.project, steps, scratch=editor)


def check_examples(skill: Skill) -> list[str]:
    """The problems of the skill's example plans when they run on their fixtures ([] when every step works)."""
    found = []
    for example in skill.examples:
        for number, step in enumerate(dry_run_example(example), start=1):
            if step.error:
                found.append(f"examples/{example['file']} step {number} ({step.cmd}): {step.error}")
    return found


# ----------------------------------------------------------------------------- packages (.zip)
def _unsafe_member(info: zipfile.ZipInfo) -> str:
    """Why a .zip entry may not be extracted ("" when it is safe): the rule of extension packages (no absolute
    path, no '..', no drive, no link), also no backslash, no program file and no file over 2 MB."""
    name = info.filename
    pure = PurePosixPath(name)
    if (pure.is_absolute() or ".." in pure.parts or ":" in name or "\\" in name
            or (info.external_attr >> 16) & 0o170000 == 0o120000):
        return f"The .zip contains an unsafe path or link: {name}"
    if not info.is_dir() and pure.suffix.lower() in CODE_SUFFIXES:
        return f"{name} is a program file: a skill holds no code."
    if info.file_size > MAX_FILE_BYTES:
        return f"{name} is larger than 2 MB."
    return ""


def _stage(path: Path) -> tuple[Path, tempfile.TemporaryDirectory | None]:
    """(the skill folder, the staging folder to clean up or None) for a folder or a .zip."""
    path = Path(path)
    if path.is_dir():
        return path, None
    if path.suffix.lower() != ".zip" or not path.is_file():
        raise SkillError("Choose a skill folder or a .zip file.")
    staging = tempfile.TemporaryDirectory(prefix="cutroom-skill-")
    root = Path(staging.name)
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_FILES or sum(info.file_size for info in infos) > MAX_PACKAGE_BYTES:
                raise SkillError(f"The skill is too large (at most {MAX_FILES} files and 20 MB).")
            unsafe = [problem for problem in map(_unsafe_member, infos) if problem]
            if unsafe:
                raise SkillError(unsafe)
            for info in infos:
                target = root.joinpath(*PurePosixPath(info.filename).parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as stream:
                    data = stream.read(MAX_FILE_BYTES + 1)  # Whatever the header declares.
                if len(data) > MAX_FILE_BYTES:
                    raise SkillError(f"{info.filename} is larger than 2 MB.")
                target.write_bytes(data)
    except zipfile.BadZipFile as error:
        staging.cleanup()
        raise SkillError(f"Not a valid .zip file: {error}") from error
    except BaseException:
        staging.cleanup()
        raise
    children = list(root.iterdir())
    folder = root
    if not (root / MANIFEST).is_file() and len(children) == 1 and children[0].is_dir():
        folder = children[0]  # A single wrapping folder is allowed (export_zip writes one).
    return folder, staging


def _digest(folder: Path) -> str:
    """One hash over the names and bytes of every file in the folder (an edited copy has another)."""
    digest = hashlib.sha256()
    for path in sorted(p for p in Path(folder).rglob("*") if p.is_file()):
        digest.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


def _write_json(path: Path, data: dict) -> None:
    """Write atomically: a temporary file in the same folder, then replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def bundled_dir() -> Path:
    """The first-party skills shipped with Cutroom: skills/ next to this file, or inside the installed app."""
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "skills"


# ----------------------------------------------------------------------------- the store
class SkillStore:
    """The installed skills of one data folder: <data>/skills/<id>/ and <data>/skills/state.json (the owner's on /
    off choice per skill, which ones are first-party, the files' hash at install, and the first-party skills the
    owner removed, which first_party() never brings back). A skill's templates go into the template library
    (``template_store``, by default <data>/templates, the library the window opens)."""

    def __init__(self, data_dir, *, template_store=None):
        self.data_dir = Path(data_dir)
        self.root = self.data_dir / "skills"
        self.state_path = self.root / STATE_FILE
        self._template_store = template_store

    # -- state
    def _state(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("format") == STATE_FORMAT:
                data.setdefault("skills", {})
                data.setdefault("removed", [])
                data.setdefault("counter", 0)
                return data
        except (OSError, ValueError):
            pass
        return {"format": STATE_FORMAT, "version": 1, "skills": {}, "removed": [], "counter": 0}

    def _save_state(self, data: dict) -> None:
        _write_json(self.state_path, data)

    @staticmethod
    def _tick(data: dict) -> int:
        data["counter"] = int(data.get("counter", 0)) + 1
        return data["counter"]

    def templates(self):
        if self._template_store is None:
            from template_format import TemplateStore
            self._template_store = TemplateStore(self.data_dir / "templates")
        return self._template_store

    # -- reading
    def folder(self, skill_id: str) -> Path:
        if not isinstance(skill_id, str) or not _ID.fullmatch(skill_id):
            raise SkillError(f"There is no skill '{skill_id}'.")
        return self.root / skill_id

    def _with_state(self, skill: Skill, state: dict) -> Skill:
        entry = state["skills"].get(skill.id, {})
        skill.enabled = bool(entry.get("enabled", True))  # A folder without a recorded choice is on (no code runs).
        skill.first_party = bool(entry.get("first_party", False))
        return skill

    def list(self) -> list[Skill]:
        """The installed skills that read cleanly, by name (problems() names the others)."""
        if not self.root.is_dir():
            return []
        state, result = self._state(), []
        for folder in sorted(self.root.iterdir()):
            if not folder.is_dir() or not _ID.fullmatch(folder.name) or not (folder / MANIFEST).is_file():
                continue
            try:
                skill = read_skill(folder)
            except SkillError:
                continue
            if skill.id == folder.name:
                result.append(self._with_state(skill, state))
        return sorted(result, key=lambda skill: (skill.name.casefold(), skill.id))

    def get(self, skill_id: str) -> Skill:
        folder = self.folder(skill_id)
        if not (folder / MANIFEST).is_file():
            raise SkillError(f"There is no skill '{skill_id}' installed.")
        skill = read_skill(folder)
        if skill.id != skill_id:
            raise SkillError(f"The folder of '{skill_id}' holds the skill '{skill.id}'.")
        return self._with_state(skill, self._state())

    def problems(self) -> dict[str, list[str]]:
        """Every installed skill folder and its problems ([] when it is valid) - the Self-Test's check."""
        if not self.root.is_dir():
            return {}
        result = {}
        for folder in sorted(self.root.iterdir()):
            if folder.is_dir() and _ID.fullmatch(folder.name):
                found = problems(folder)
                if not found and read_skill(folder).id != folder.name:
                    found = [f"The folder '{folder.name}' holds a skill with another id."]
                result[folder.name] = found
        return result

    def enabled(self, goal: str = "") -> list[Skill]:
        """The skills switched on, only those for ``goal`` when one is given."""
        return [skill for skill in self.list() if skill.enabled and (not goal or goal in skill.goals)]

    def edited(self, skill_id: str) -> bool:
        """Whether the installed files differ from what was installed (the owner edited them)."""
        entry = self._state()["skills"].get(skill_id, {})
        return entry.get("digest") is not None and _digest(self.folder(skill_id)) != entry.get("digest")

    # -- changing
    def install(self, path, *, enable: bool = True, replace: bool = False, first_party: bool = False) -> Skill:
        """Install a skill from a folder or a .zip after checking it (SkillError lists every problem); its
        templates go into the template library. A skill already installed is replaced only with ``replace``."""
        folder, staging = _stage(Path(path))
        try:
            skill = read_skill(folder, check_version=True)
            target = self.folder(skill.id)
            if target.exists() and not replace:
                raise SkillError(f"'{skill.name}' is already installed. Remove it first or replace it.")
            self.root.mkdir(parents=True, exist_ok=True)
            temporary = Path(tempfile.mkdtemp(prefix=f".{skill.id}.", dir=self.root))
            try:
                shutil.copytree(folder, temporary, dirs_exist_ok=True)
                self._install_templates(temporary / "templates")
                if target.exists():
                    shutil.rmtree(target)
                file_moves.replace(temporary, target)  # A scanner's brief hold on the new folder is waited out.
            finally:
                if temporary.exists():
                    shutil.rmtree(temporary, ignore_errors=True)
        finally:
            if staging is not None:
                staging.cleanup()
        state = self._state()
        state["skills"][skill.id] = {"enabled": bool(enable), "first_party": bool(first_party),
                                     "digest": _digest(target), "installed": time.strftime(_STAMP),
                                     "version": skill.version, "templates": list(skill.templates),
                                     "changed": self._tick(state)}
        state["removed"] = [ident for ident in state["removed"] if ident != skill.id]
        self._save_state(state)
        return self.get(skill.id)

    def _install_templates(self, folder: Path) -> list[str]:
        """Save the skill's templates into the library (template_format.TemplateStore.save): pictures from
        templates/assets/, a preview from templates/<name>.png when there is one."""
        from template_format import TemplateError
        saved = []
        for path in _template_files(folder):
            template = json.loads(path.read_text(encoding="utf-8"))
            assets = {name: folder / "assets" / name for name in template.get("assets", {})
                      if (folder / "assets" / name).is_file()}
            for record in template.get("fonts", {}).values():
                for key in ("file", "licence"):
                    if isinstance(record.get(key), str) and (folder / "fonts" / record[key]).is_file():
                        record[key] = str(folder / "fonts" / record[key])
            preview = path.with_suffix(".png")
            try:
                saved.append(self.templates().save(template, assets=assets or None,
                                                   preview=preview if preview.is_file() else None))
            except (TemplateError, OSError) as error:
                raise SkillError(f"templates/{path.name} could not enter the template library: {error}") from error
        return saved

    def remove(self, skill_id: str) -> None:
        """Remove an installed skill (its templates stay in the library: placed instances may use them). A
        first-party skill the owner removed is not installed again by first_party()."""
        target = self.folder(skill_id)
        if not target.is_dir():
            raise SkillError(f"There is no skill '{skill_id}' installed.")
        if target.resolve().parent != self.root.resolve():
            raise SkillError("Refusing to remove a folder outside the skills folder.")
        shutil.rmtree(target)
        state = self._state()
        entry = state["skills"].pop(skill_id, {})
        if entry.get("first_party") and skill_id not in state["removed"]:
            state["removed"].append(skill_id)
        self._save_state(state)

    def set_enabled(self, skill_id: str, on: bool) -> Skill:
        """Switch a skill on or off (the owner's choice; the latest choice also ranks skills in for_plan)."""
        skill = self.get(skill_id)
        state = self._state()
        entry = state["skills"].setdefault(skill_id, {"first_party": False})
        entry["enabled"] = bool(on)
        entry["changed"] = self._tick(state)
        self._save_state(state)
        skill.enabled = bool(on)
        return skill

    def export_zip(self, skill_id: str, path) -> Path:
        """One .zip (<id>/...) of the installed skill's files, ready for install() on another PC."""
        skill = self.get(skill_id)
        target = Path(path)
        if target.suffix.lower() != ".zip":
            target = target.with_name(target.name + ".zip")
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
            for item in sorted(p for p in skill.folder.rglob("*") if p.is_file()):
                bundle.write(item, f"{skill.id}/{item.relative_to(skill.folder).as_posix()}")
        return target

    def first_party(self, folder=None) -> list[str]:
        """Install the bundled first-party skills (``folder``, by default bundled_dir()) that are not here yet, and
        update those whose installed files are untouched; an edited copy is never overwritten, a skill of the
        owner's with the same id is never replaced, and one the owner removed stays removed. Every skill keeps its
        on / off choice (a new one is on). Returns the ids installed or updated."""
        source = Path(folder) if folder is not None else bundled_dir()
        if not source.is_dir():
            return []
        done = []
        for child in sorted(source.iterdir()):
            if not (child / MANIFEST).is_file():
                continue
            try:
                ident = json.loads((child / MANIFEST).read_text(encoding="utf-8")).get("id", "")
                state = self._state()
                if ident in state["removed"]:
                    continue
                entry = state["skills"].get(ident)
                target = self.folder(ident)
                if target.exists():
                    if not entry or not entry.get("first_party") or self.edited(ident):
                        continue
                    if _digest(child) == entry.get("digest"):
                        continue
                    self.install(child, enable=entry.get("enabled", True), replace=True, first_party=True)
                else:
                    self.install(child, enable=True, first_party=True)
            except (SkillError, OSError, ValueError, AttributeError):
                continue  # A bundled skill that does not install is the Self-Test's and the tests' to report.
            done.append(ident)
        return done


# ----------------------------------------------------------------------------- progressive loading
@dataclass
class SkillSelection:
    """What one plan reads of the skills (for_plan)."""
    goal: str
    text: str = ""                                   # The prompt's Skills section ("" when no enabled skill fits).
    listed: list = field(default_factory=list)       # Ids of the enabled skills for the goal, best first.
    loaded: list = field(default_factory=list)       # Ids whose full text is in ``text`` (at most two).
    language: str = ""                               # The transcript's language used for the choice ("" unknown).
    budget_chars: int = LOCAL_BUDGET
    prefer: list = field(default_factory=list)       # Command ids the loaded skills prefer.
    avoid: list = field(default_factory=list)        # Command ids the loaded skills avoid.
    notes: list = field(default_factory=list)        # What was left out and why.


def budget_for(provider) -> int:
    """The characters of skill text one plan reads: 8 000 for a model on this PC, 24 000 otherwise."""
    ident = provider if isinstance(provider, str) else getattr(provider, "id", "")
    from ai_providers import PROVIDERS
    info = PROVIDERS.get(ident)
    return LOCAL_BUDGET if info is not None and not info.leaves_pc else REMOTE_BUDGET


def script_language(text: str) -> str:
    """The language of a text by its script: "ur" (Arabic script with Urdu letters), "ar" (Arabic script),
    "hi" (Devanagari), "en" (Latin), or "" for too few letters to say."""
    arabic = devanagari = latin = urdu = 0
    for char in text:
        code = ord(char)
        if (0x0600 <= code <= 0x06FF or 0x0750 <= code <= 0x077F or 0x08A0 <= code <= 0x08FF
                or 0xFB50 <= code <= 0xFDFF or 0xFE70 <= code <= 0xFEFF):
            arabic += 1
            urdu += char in _URDU_LETTERS
        elif 0x0900 <= code <= 0x097F:
            devanagari += 1
        elif char.isalpha() and code < 0x0250:
            latin += 1
    if arabic + devanagari + latin < 20:
        return ""
    best = max((arabic, "arabic"), (devanagari, "devanagari"), (latin, "latin"))[1]
    if best == "arabic":
        return "ur" if urdu >= max(2, arabic // 50) else "ar"
    return "hi" if best == "devanagari" else "en"


def project_language(project) -> str:
    """The language of the words on the project's timeline (its transcript), by script."""
    from auto_plan import timeline_transcript
    text, _shortened = timeline_transcript(project, max_chars=6000)
    return script_language(re.sub(r"\[[\d.\s-]+\]", " ", text))


def _shown(value):
    """An example's arguments as the model reads them: the fixture's "@name" stand-ins become <name>."""
    if isinstance(value, str) and value.startswith("@") and value[1:] not in PLANNER_PLACEHOLDERS:
        return f"<{value[1:]}>"
    if isinstance(value, list):
        return [_shown(item) for item in value]
    if isinstance(value, dict):
        return {key: _shown(item) for key, item in value.items()}
    return value


def example_text(example: dict) -> str:
    """One approved example plan as a few lines of the prompt."""
    lines = [f"Approved example plan ({example['goal']}): {example.get('summary', '')}".rstrip(),
             "  (its <names> stand for the ids of the example's project: use this project's ids)"]
    for step in example["steps"]:
        reason = f" - {step['reason']}" if step.get("reason") else ""
        lines.append(f"  - {step['cmd']} {json.dumps(_shown(step.get('args', {})), ensure_ascii=False)}{reason}")
    return "\n".join(lines)


def _rank(skill: Skill, goal: str, language: str, chosen, state: dict) -> tuple:
    """Goal match (the goal's place in the skill's goals), then the project's language, then the owner's latest
    choice (the skill switched on or installed most recently first)."""
    position = chosen.index(skill.id) if chosen and skill.id in chosen else len(chosen or ())
    fit = 0 if language and language in skill.languages else 1
    changed = state["skills"].get(skill.id, {}).get("changed", 0)
    return position, skill.goals.index(goal), fit, -changed, skill.name.casefold(), skill.id


def _skill_block(skill: Skill, goal: str, room: int, *, may_shorten: bool) -> tuple[str, list[str]]:
    """The full text of one skill within ``room`` characters: SKILL.md (shortened at a paragraph only when it is the
    first skill and does not fit whole), its preferences, then as many of its examples for the goal as fit."""
    notes = []
    head = f"Skill \"{skill.name}\" ({skill.id}):"
    body = skill.text
    if len(head) + 1 + len(body) > room:
        if not may_shorten:
            return "", [f"{skill.id}: not loaded, its text is longer than the room left in this model's budget."]
        marker = "\n[The rest of this skill did not fit this model's reading budget.]"
        limit = room - len(head) - 1 - len(marker)
        cut = body.rfind("\n\n", 0, max(0, limit))
        if limit < 200 or cut < 200:
            return "", [f"{skill.id}: not loaded, its text does not fit this model's budget."]
        body = body[:cut].rstrip() + marker
        notes.append(f"{skill.id}: its text was shortened to fit this model's budget.")
    block = f"{head}\n{body}"
    wishes = []
    if skill.prefer:
        wishes.append(f"Commands this skill prefers: {', '.join(skill.prefer)}.")
    if skill.avoid:
        wishes.append(f"Commands it avoids: {', '.join(skill.avoid)}.")
    if wishes and len(block) + 1 + len(" ".join(wishes)) <= room:
        block += "\n" + " ".join(wishes)
    for example in (item for item in skill.examples if item["goal"] == goal):
        text = example_text(example)
        if len(block) + 1 + len(text) > room:
            notes.append(f"{skill.id}: an example plan ({example['file']}) was left out to stay within the budget.")
            continue
        block += "\n" + text
    return block, notes


def for_plan(goal: str, store: SkillStore | None, *, budget_chars: int = LOCAL_BUDGET, project=None,
             language: str = "", chosen=None) -> SkillSelection:
    """The skills one plan of ``goal`` reads, within ``budget_chars`` characters (budget_for(provider)): the names
    and descriptions of every enabled skill whose goals include the goal, then the full text (SKILL.md, preferences,
    the example plans for the goal) of at most two of them - chosen by goal match, then the project's language
    (``language``, or the script of ``project``'s transcript; a skill written for other languages is listed but not
    loaded), then the owner's latest choice. ``chosen`` (skill ids, the Director's or the owner's pick) loads only
    those, in that order. A ``project`` without words (no transcript on its timeline) loads no skill written for
    talks in some languages - it is listed only: the owner's family video with no words got the Bayan etiquette
    skill's 3.8 KB (audit item 3, 14 November); a skill for every language (a Learn style) still loads. The whole
    text, heading included, stays within the budget."""
    selection = SkillSelection(goal, budget_chars=budget_chars)
    if store is None:
        return selection
    language = language or (project_language(project) if project is not None else "")
    selection.language = language
    if project is not None and not language:
        from auto_plan import has_words
        wordless = not has_words(project)
    else:
        wordless = False
    state = store._state()
    fitting = sorted(store.enabled(goal), key=lambda skill: _rank(skill, goal, language, chosen, state))
    if not fitting:
        return selection
    selection.listed = [skill.id for skill in fitting]
    candidates = [skill for skill in fitting if chosen is None or skill.id in chosen]
    loadable = []
    for skill in candidates:
        if wordless and skill.languages:
            selection.notes.append(f"{skill.id}: not loaded, it is written for talks ({', '.join(skill.languages)}) "
                                   f"and this video has no words.")
            continue
        if language and skill.languages and language not in skill.languages:
            selection.notes.append(f"{skill.id}: not loaded, written for {', '.join(skill.languages)} and the "
                                   f"transcript is {language}.")
            continue
        loadable.append(skill)
    marker = " [its full text follows]"
    lines, shown = [SKILLS_HEADING], []
    for skill in fitting:
        line = f"- {skill.name} ({skill.id}): {skill.description}"
        if len("\n".join(lines + [line])) + MAX_LOADED * len(marker) > budget_chars // 3:
            selection.notes.append(f"{skill.id}: not listed, the list of skills is at its share of the budget.")
            continue
        lines.append(line)
        shown.append(skill.id)
    if not shown:
        selection.notes.append("No skill is listed: the budget is too small for the list.")
        return selection
    used = len("\n".join(lines)) + MAX_LOADED * len(marker)  # Room kept for the marks of the loaded skills.
    blocks = []
    for skill in loadable:
        if len(blocks) >= MAX_LOADED:
            break
        block, notes = _skill_block(skill, goal, budget_chars - used - 2, may_shorten=not blocks)
        selection.notes += notes
        if not block:
            continue
        blocks.append(block)
        used += len(block) + 2
        selection.loaded.append(skill.id)
        selection.prefer += [cid for cid in skill.prefer if cid not in selection.prefer]
        selection.avoid += [cid for cid in skill.avoid if cid not in selection.avoid]
    lines = [lines[0]] + [line + (marker if ident in selection.loaded else "")
                          for line, ident in zip(lines[1:], shown)]
    selection.text = "\n\n".join(["\n".join(lines)] + blocks)
    return selection


# ----------------------------------------------------------------------------- Learn: a style profile as a skill
def _slug(text: str) -> str:
    """Lowercase letters, digits and dashes; a name in another script gets a short hash of itself instead."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")[:50].strip("-")
    return slug or hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


def from_style_profile(profile: dict, *, name: str = "", notes: str = "", folder=None, goals=None) -> Path:
    """A skill folder made from a Learn style profile (style_profiles.py: the measured cut rhythm and tool use,
    with the owner's notes for the style): skill.json, SKILL.md with the numbers as instructions and Do / Don't
    rules, and prefer.json from the measured tool use. ``profile`` is a profile or a stored version of one
    ({"number", "profile"}); ``folder`` is where the skill is written (by default a new temporary folder). The
    folder is checked like an install before it is returned."""
    from version import APP_VERSION
    if isinstance(profile, dict) and isinstance(profile.get("profile"), dict):
        profile = profile["profile"]
    if not isinstance(profile, dict) or not profile.get("shots", {}).get("count"):
        raise SkillError("This style profile has no measured shots to teach.")
    title = (name or str(profile.get("source") or "Learned")).strip()[:60]
    ident = f"style-{_slug(title)}"
    shots, usage = profile["shots"], profile.get("usage", {})
    seconds = lambda ms: f"{int(ms) / 1000:.1f} s"  # noqa: E731 - a local formatter
    rhythm = (f"{profile.get('cuts_per_minute', 0)} cuts a minute, median shot {seconds(shots['median_ms'])} "
              f"(most shots between {seconds(shots['p10_ms'])} and {seconds(shots['p90_ms'])})")
    lines = [f"# {title} style", "", "## When to use",
             f"Edits that should follow the rhythm of \"{title}\", learned by Cutroom from {profile.get('source')} "
             f"({profile.get('kind', 'reference')}).", "", "## Instructions",
             f"- Aim for {profile.get('cuts_per_minute', 0)} cuts a minute.",
             f"- Keep the median shot near {seconds(shots['median_ms'])}; the mean shot was "
             f"{seconds(shots.get('mean_ms', shots['median_ms']))}.",
             f"- Most shots last between {seconds(shots['p10_ms'])} and {seconds(shots['p90_ms'])}.",
             f"- Shot-length variety (spread) was {shots.get('spread', 0)}: "
             + ("mix short and long shots." if shots.get("spread", 0) >= 0.5 else "keep shot lengths even.")]
    shares = (("transitions_per_cut", "transitions at"), ("speed_changed_share", "speed changes on"),
              ("color_effect_share", "colour work on"), ("audio_cleanup_share", "audio cleanup on"))
    for key, words in shares:
        if key in usage:
            unit = "of the cuts" if key == "transitions_per_cut" else "of the clips"
            lines.append(f"- The reference had {words} {usage[key]:.0%} {unit}.")
    lines += ["", "## Do", f"- Cut so that shots fall between {seconds(shots['p10_ms'])} and "
              f"{seconds(shots['p90_ms'])}.", "", "## Don't",
              f"- Don't leave a shot much longer than {seconds(shots['p90_ms'])} unless the words need it.",
              f"- Don't cut faster than {seconds(shots['p10_ms'])} a shot."]
    note_text = str(notes or "").strip()
    if note_text:
        lines += ["", "## The owner's notes for this style"]
        room = max(0, MAX_TEXT_CHARS - len("\n".join(lines)) - 10)
        if len(note_text) > room:
            cut = note_text.rfind("\n", 0, room)
            note_text = note_text[:cut if cut > 0 else room].rstrip()  # At a line where one fits.
        lines.append(note_text)
    prefer, avoid = [], []
    if usage:
        (prefer if usage.get("transitions_per_cut", 0) >= 0.3 else
         avoid if usage.get("transitions_per_cut", 0) == 0 else []).append("transition.add")
        (prefer if usage.get("speed_changed_share", 0) >= 0.2 else
         avoid if usage.get("speed_changed_share", 0) == 0 else []).append("clip.speed")
        if usage.get("audio_cleanup_share", 0) >= 0.5:
            prefer.append("audio.processing")
    manifest = {"id": ident, "name": f"{title} style"[:80],
                "description": f"Cut rhythm learned in Learn: {rhythm}."[:400],
                "goals": list(goals or [goal for goal in _goals() if goal != "captions"]), "languages": [],
                "version": "1.0", "cutroom_versions": f">={APP_VERSION}", "requires": [],
                "use_when": f"Edits that should follow the rhythm of {title}.",
                "author": "Cutroom Learn (style profile)"}
    target = Path(folder) if folder is not None else Path(tempfile.mkdtemp(prefix="cutroom-style-skill-")) / ident
    write_skill(target, manifest, "\n".join(lines), prefer={"prefer": prefer, "avoid": avoid} if usage else None)
    read_skill(target)
    return target


# ----------------------------------------------------------------------------- the skill.* commands (Editor methods)
def _store(editor) -> SkillStore:
    store = getattr(editor, "skill_store", None)
    if store is None:
        raise ValueError("The skills are not open here.")
    return store


def skill_list(self, goal: str = "") -> list:
    """The installed skills (id, name, goals, on / off), only those for ``goal`` when one is given."""
    if goal and goal not in _goals():
        raise ValueError(f"'{goal}' is not an Auto Edit goal ({', '.join(_goals())}).")
    return [{"id": skill.id, "name": skill.name, "goals": list(skill.goals), "enabled": skill.enabled}
            for skill in _store(self).list() if not goal or goal in skill.goals]


def skill_enable(self, skill_id: str) -> str:
    """Switch a skill on (Auto Edit's planner reads it for its goals). Returns its id."""
    return _store(self).set_enabled(skill_id, True).id


def skill_disable(self, skill_id: str) -> str:
    """Switch a skill off (the planner no longer reads it; it stays installed). Returns its id."""
    return _store(self).set_enabled(skill_id, False).id


def skill_capture(self, minutes: int = 0, goal: str = "", name: str = "") -> dict:
    """A draft skill from the open project's own recent edit (skill_capture.py): its steps in plain words with
    typical values, prefer / avoid, the goals and the owner's rules. ``minutes`` 0 reads everything since the project
    was opened or last saved. Nothing is saved: only the owner's Save in the review dialog installs it."""
    from skill_capture import capture
    _store(self)
    return capture(self, minutes, goal, name)


METHODS = {"skill_list": skill_list, "skill_enable": skill_enable, "skill_disable": skill_disable,
           "skill_capture": skill_capture}


def attach(editor_class) -> None:
    """Give the Editor class the skill.* command methods and its ``skill_store`` (None until the window opens one)."""
    if "skill_store" not in editor_class.__dict__:
        editor_class.skill_store = None
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["LOCAL_BUDGET", "MAX_LOADED", "MAX_TEXT_CHARS", "METHODS", "REMOTE_BUDGET", "Skill", "SkillError",
           "SkillSelection", "SkillStore", "attach", "budget_for", "bundled_dir", "check_examples", "dry_run_example",
           "example_text", "for_plan", "from_style_profile", "problems", "project_language", "read_skill",
           "script_language", "write_skill"]
