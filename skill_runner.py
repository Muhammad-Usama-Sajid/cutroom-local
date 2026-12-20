"""The Nafay 3D skills, run as they are (owner, 21 Nov 2026: "I just want every of his things implemented in
mine"; decision 84). His three free Claude Code skills - AI Video Editor (a talking-head video edited, graphics drawn
in code), Faceless Shorts (a narrated Short from a topic) and Stream Clips (vertical clips from long streams) - are
not rebuilt in Cutroom: Claude Code on this PC runs them, under the owner's own Claude plan, and Cutroom brings the
finished videos in as new sequences.

The skills' files stay the owner's copy (D:\\projects\\Cutroom-Research\\nafay3d-2026-11-21\\skills, a setting).
They are never copied into the repo nor into the owner's ~/.claude: install() unzips them into
<data dir>/skills_work/.claude/skills/<name>/, and each run is a fresh job folder inside skills_work
(skills_work/jobs/<time>-<skill>/). Claude Code started there finds them as project skills (checked with Claude Code
2.1.326, 21 Nov 2026: a job folder below skills_work lists them).

How a run starts (run()):

  claude.exe -p --output-format stream-json --verbose --model <model> --tools Bash,Read,Write,Edit,Glob,Grep,Skill
             --allowedTools "Bash Read Write Edit Glob Grep Skill" --permission-mode dontAsk --permission-prompts none
             --setting-sources project --strict-mcp-config --no-session-persistence --add-dir <skills_work>

  the request is written to its stdin. Only the tools the skills need (Skill loads the skill; Bash runs its
  scripts); dontAsk + no prompts: nothing waits for a person, anything else is refused. --setting-sources project:
  none of the owner's own Claude Code settings or hooks; no MCP servers. Claude Code's environment has no API key
  (claude_cli.child_env: the plan, not a billed key), Cutroom's FFmpeg first on PATH, STREAMCLIPS_HOME in
  skills_work (Stream Clips writes its clips and cache there, not in ~/StreamClips) and FACELESS_HOME in skills_work
  (Faceless Shorts keeps its venv and voice there, not in ~/.faceless-shorts), and the downloads and caches (Whisper
  models, uv / pip caches, the Playwright browser, temp files) in skills_work/cache (HOMES). "python" on its PATH is
  the skills' own venv (skills_work/python, ensure_python): ai-video-editor installs its packages there, never into
  the owner's Python. Stream Clips' own venv stays in ~/.streamclips (the skill fixes that place).

The request tells Claude to use the skill, take its defaults ("Just go"), never ask or wait, and end with one JSON
line naming the finished MP4s. The stream-json events become progress lines; the whole log is kept in the job
folder (log.txt, events.jsonl). Cancel and the time cap end the whole process tree (engines.kill_tree), and
proc_guard ends it with Cutroom. Tokens are counted from Claude Code's result as claude_cli counts them (and go into
an edit's meter through ai_providers.record_request).

Each skill's own first-use setup (pip packages in its private venv, the Playwright browser, the Kokoro voice,
Whisper models) runs inside the first job: the owner allows installs and downloads (DEPENDENCIES.md lists them).

import_results() brings the finished MP4s into an Editor: the content check first (content_policy; a held or
blocked file is left out with the reason), then ONE undo group with a new sequence per video at the video's size.
SkillResult.used_lines() gives the "What Vidu used" lines (the skill, its style, the time, the tokens).

From the window: the Vidu chat's words (edit_brief.skill_route: "make a faceless short about ...", "make clips from
this stream <link>", "is lambi video se shorts nikalo") and Auto Edit > Vidu Skills start run_route() as a background
job (vidu_window.ViduController.start_skill); "stop" in the chat cancels it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import zipfile

PROVIDER_ID = "claude_cli"  # The same provider row as Cutroom's other Claude Code requests (claude_cli.py).
DEFAULT_MODEL = "opus"
DEFAULT_SOURCE = Path(r"D:\projects\Cutroom-Research\nafay3d-2026-11-21\skills")
SETTINGS_FILE = "skill_runner.json"   # In the data folder: {"source": "<the folder with the three zips>"}
WORK_FOLDER = "skills_work"
INSTALL_MARK = ".cutroom-install.json"
TOOLS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep", "Skill")
DEFAULT_TIMEOUT_S = 120 * 60  # The first run of a skill also installs it (venv, voice, Whisper, browser).
LOG_TAIL = 15
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# The skills' downloads and caches, kept in skills_work/cache/<name> (21 Nov 2026: the first setup filled drive C:):
# the Whisper models (Hugging Face), uv's and pip's caches and Python builds, the Playwright browser, the temp files.
HOMES = {"HF_HOME": "huggingface", "UV_CACHE_DIR": "uv", "UV_PYTHON_INSTALL_DIR": "uv-python",
         "PIP_CACHE_DIR": "pip", "PLAYWRIGHT_BROWSERS_PATH": "ms-playwright", "TEMP": "tmp", "TMP": "tmp"}


class SkillError(RuntimeError):
    """A skill run that did not finish, in words for the owner (with the last lines of its log)."""


@dataclass(frozen=True)
class SkillInfo:
    name: str     # The skill's folder and its name in SKILL.md.
    zip_name: str  # The file in the source folder.
    title: str    # For the owner.
    licence: str  # From the skill's README.


SKILLS = {
    "ai-video-editor": SkillInfo("ai-video-editor", "ai-video-editor.zip", "AI Video Editor (Nafay 3D)",
                                 "free skill by Nafay 3D (no licence file; used for the owner's own videos)"),
    "faceless-shorts": SkillInfo("faceless-shorts", "faceless-shorts-skill.zip", "Faceless Shorts (Nafay 3D)",
                                 "free skill by Nafay 3D: code, stories, drawings and sound free to use in videos"),
    "stream-clips": SkillInfo("stream-clips", "stream-clips.zip", "Stream Clips (Nafay 3D)",
                              "free skill by Nafay 3D (no licence file; used for the owner's own videos)"),
}


def skill_info(name: str) -> SkillInfo:
    try:
        return SKILLS[str(name).strip().lower()]
    except KeyError:
        raise ValueError(f"There is no skill called {name!r}. The skills: {', '.join(SKILLS)}.") from None


# ----------------------------------------------------------------------------- folders and install
def work_dir(data_dir) -> Path:
    return Path(data_dir) / WORK_FOLDER


def skills_dir(data_dir) -> Path:
    return work_dir(data_dir) / ".claude" / "skills"


def source_dir(data_dir, source=None) -> Path:
    """The folder with the three zips: ``source``, else the data folder's setting, else DEFAULT_SOURCE."""
    if source:
        return Path(source)
    try:
        saved = json.loads((Path(data_dir) / SETTINGS_FILE).read_text(encoding="utf-8")).get("source")
    except (OSError, ValueError, AttributeError):
        saved = None
    return Path(saved) if saved else DEFAULT_SOURCE


def save_source(data_dir, source) -> Path:
    """Remember the folder with the skills' zips (the setting)."""
    target = Path(data_dir) / SETTINGS_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"source": str(source)}, indent=1), encoding="utf-8")
    return target


def _digest(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            sha.update(block)
    return sha.hexdigest()


def _members(archive: zipfile.ZipFile, name: str) -> list[tuple[zipfile.ZipInfo, Path]]:
    """(member, its path inside the skill's folder): the zip's top folder (the skill's name, or another single top
    folder) is dropped. A path that would leave the folder is refused."""
    infos = [info for info in archive.infolist() if info.filename.strip("/")]
    tops = {info.filename.replace("\\", "/").split("/", 1)[0] for info in infos}
    strip = len(tops) == 1 and all("/" in info.filename.replace("\\", "/") or info.is_dir() for info in infos)
    found = []
    for info in infos:
        parts = [part for part in info.filename.replace("\\", "/").split("/") if part]
        if strip:
            parts = parts[1:]
        if not parts:
            continue
        if any(part == ".." for part in parts) or ":" in parts[0] or info.filename.startswith(("/", "\\")):
            raise ValueError(f"The skill's zip {name} holds a file outside its folder ({info.filename}).")
        found.append((info, Path(*parts)))
    return found


def install(data_dir, source=None, *, names=None, force: bool = False) -> dict:
    """Unzip the skills into <data dir>/skills_work/.claude/skills/<name>/ (only what changed since the last
    install: each folder keeps the zip's checksum). {name: "installed" | "up to date" | "missing: <why>"}."""
    folder = source_dir(data_dir, source)
    target_root = skills_dir(data_dir)
    target_root.mkdir(parents=True, exist_ok=True)
    report = {}
    for name in names or SKILLS:
        info = skill_info(name)
        archive_path = folder / info.zip_name
        if not archive_path.is_file():
            report[info.name] = f"missing: {archive_path} was not found"
            continue
        digest = _digest(archive_path)
        target = target_root / info.name
        mark = target / INSTALL_MARK
        try:
            same = json.loads(mark.read_text(encoding="utf-8")).get("sha256") == digest
        except (OSError, ValueError, AttributeError):
            same = False
        if same and not force and (target / "SKILL.md").is_file():
            report[info.name] = "up to date"
            continue
        fresh = target_root / f".{info.name}.new"
        shutil.rmtree(fresh, ignore_errors=True)
        with zipfile.ZipFile(archive_path) as archive:
            for member, inside in _members(archive, info.zip_name):
                destination = fresh / inside
                if member.is_dir():
                    destination.mkdir(parents=True, exist_ok=True)
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as reader, open(destination, "wb") as writer:
                    shutil.copyfileobj(reader, writer)
        if not (fresh / "SKILL.md").is_file():
            shutil.rmtree(fresh, ignore_errors=True)
            report[info.name] = f"missing: {info.zip_name} has no SKILL.md"
            continue
        (fresh / INSTALL_MARK).write_text(json.dumps({"zip": str(archive_path), "sha256": digest,
                                                      "installed": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1),
                                          encoding="utf-8")
        shutil.rmtree(target, ignore_errors=True)
        os.replace(fresh, target)
        report[info.name] = "installed"
    return report


def installed(data_dir, name: str) -> bool:
    return (skills_dir(data_dir) / skill_info(name).name / "SKILL.md").is_file()


# ----------------------------------------------------------------------------- the requests
FINAL_LINE = ('{"files": ["<the full path of each finished MP4>"], "extras": ["<other files for the owner, for '
              'example POSTING.md or clips.json>"], "style": "<the style used>", "summary": "<one short plain '
              'sentence>"}')
FAILED_LINE = '{"files": [], "error": "<what went wrong, in one plain sentence>"}'


def request_text(skill: str, task: str, job: Path) -> str:
    """The request for one run: use the skill, its defaults, no questions, work in the job folder, the JSON line."""
    info = skill_info(skill)
    return (
        f"Use the {info.name} skill (it is installed in this project's .claude/skills folder) to do this:\n"
        f"{task.strip()}\n\n"
        "How to run - you run alone; nobody can answer questions:\n"
        "- Never ask the user anything and never wait for an answer or an OK. Where the skill says to ask, to show "
        "a plan, a list or stills and wait, take the defaults (as if the user said \"Just go\" / \"defaults\") and "
        "go on.\n"
        "- The first time, run the skill's own setup and let it install what it needs (Python packages in its own "
        "environment, models, the headless browser). Do not install anything that needs an admin password.\n"
        f"- Work in this folder: {job}. Put every file you make here unless the skill keeps it elsewhere.\n"
        "- ffmpeg and ffprobe are on PATH. Never upload or post anything.\n"
        "- Other programs on this PC use ffmpeg, Chrome and Python too. Never end processes by name (no taskkill "
        "/IM, Stop-Process -Name, killall or pkill); end only a process you started, by its PID.\n"
        "- Check the result the way the skill says (look at the contact sheet / frames) and fix what is wrong "
        "before you finish.\n"
        "- At the very end, print one JSON object alone on the last line of your answer, exactly in this form:\n"
        f"  {FINAL_LINE}\n"
        f"  If it could not be finished: {FAILED_LINE}\n"
    )


def video_edit_task(video: Path, words: str = "") -> str:
    """ai-video-editor on a copy of the video (in the job folder)."""
    return (f"Edit my video \"{video}\".\n"
            + (f"My wishes: {words.strip()}\n" if words.strip() else "")
            + "Answers to the skill's questions (use them, do not ask): cut silent parts yes, pace natural; cut "
            "mistakes yes, do not show the list first; the style that fits my wishes (warm-canvas when none is "
            "named); language: detect; captions as my wishes say (none said: no); graphics light; no check-ins. "
            "The finished file is final.mp4 in the video's _edit folder.")


def faceless_short_task(topic: str, style: str = "", words: str = "", seconds: int = 30,
                        job: Path | None = None) -> str:
    """faceless-shorts from a topic; the project goes into the job folder (new_video.sh --dir)."""
    where = f" --dir \"{job}\"" if job else ""
    return (f"Make a faceless short about: {topic.strip()}\n"
            + (f"Style: {style.strip()}.\n" if style.strip() else "Style: the one the skill's table picks for this "
               "topic.\n")
            + (f"My wishes: {words.strip()}\n" if words.strip() else "")
            + f"Defaults for everything else (Just go): length about {int(seconds)} s, the AI voice (default "
            "voice), the built-in music bed, no end line. Do not wait at \"Build it?\": build it. "
            f"Create the project with new_video.sh <style> <short-name>{where} so it lives in my folder. "
            "No YouTube upload. The finished file is the MP4 in the project's renders folder.")


def stream_clips_task(topic: str, links=(), count: int = 1, words: str = "") -> str:
    """stream-clips on links (or the streams it finds for the topic)."""
    links = [str(link).strip() for link in links or () if str(link).strip()]
    source = (f"Clip this stream: {' '.join(links)}" if links else
              "Find today's biggest streams about the topic and clip the best one")
    return (f"{source}. Topic: {topic.strip() or 'the stream'}. Make {int(count)} clip(s) in all "
            f"(--clips {int(count)}).\n"
            + (f"My wishes (use them as --focus): {words.strip()}\n" if words.strip() else "")
            + "Defaults for everything else. Never post anything. The finished files are the MP4s the skill writes, "
            "with POSTING.md and clips.json beside them.")


# ----------------------------------------------------------------------------- running Claude Code
def command(exe, model: str, work: Path) -> list[str]:
    """Claude Code's command line for a skill run (see the module's text). ``exe``: claude.exe's path, or a list
    (a stand-in program in tests)."""
    start = list(exe) if isinstance(exe, (list, tuple)) else [str(exe)]
    return start + ["-p", "--output-format", "stream-json", "--verbose", "--model", model or DEFAULT_MODEL,
                    "--tools", ",".join(TOOLS), "--allowedTools", " ".join(TOOLS),
                    "--permission-mode", "dontAsk", "--permission-prompts", "none", "--setting-sources", "project",
                    "--strict-mcp-config", "--no-session-persistence", "--add-dir", str(work)]


def python_dir(data_dir) -> Path:
    """The folder of the skills' own Python (a venv in skills_work/python): the skills run "python" and
    ai-video-editor installs its packages into it, so the owner's Python stays as it is."""
    return work_dir(data_dir) / "python" / ("Scripts" if os.name == "nt" else "bin")


def ensure_python(data_dir) -> Path:
    """Make the skills' Python once (a venv of the Python Cutroom runs on)."""
    folder = python_dir(data_dir)
    if (folder / ("python.exe" if os.name == "nt" else "python")).is_file():
        return folder
    import sys
    import proc_guard
    base = getattr(sys, "_base_executable", "") or sys.executable
    done = proc_guard.run([base, "-m", "venv", str(folder.parent)], capture_output=True, timeout=600,
                          creationflags=NO_WINDOW)
    if done.returncode:
        raise SkillError("The skills' own Python could not be made: "
                         + (done.stderr or b"").decode("utf-8", "replace").strip()[-300:])
    return folder


def child_env(data_dir, environ=None) -> dict:
    """Claude Code's environment: Cutroom's without an API key, Cutroom's FFmpeg first on PATH, the skills' output
    folders in skills_work, UTF-8 Python."""
    import claude_cli
    env = claude_cli.child_env(environ)
    folders = []
    try:
        from media_engine import discover_tools
        folders.append(str(Path(discover_tools()[0]).parent))
    except Exception:  # noqa: BLE001 - the skills then look for ffmpeg on PATH themselves
        pass
    if python_dir(data_dir).is_dir():  # "python" is the skills' own Python (ensure_python), not the owner's.
        folders.insert(0, str(python_dir(data_dir)))
    path_key = next((key for key in env if key.upper() == "PATH"), "PATH")
    env[path_key] = os.pathsep.join(folders + [env.get(path_key, "")])
    work = work_dir(data_dir)
    env["STREAMCLIPS_HOME"] = str(work / "StreamClips")
    env["FACELESS_HOME"] = str(work / "faceless-home")  # Its venv and voice, not in ~/.faceless-shorts.
    for key, name in HOMES.items():  # Downloads and caches in skills_work too: one folder holds the skills' setup.
        env[key] = str(work / "cache" / name)
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    env.setdefault("PYTHONUTF8", "1")
    env["NO_COLOR"] = "1"
    for key in [key for key in env if key.upper() in ("CLAUDE_CODE_ENTRYPOINT", "CLAUDECODE")]:
        env.pop(key)
    return env


def _short(text, limit: int = 160) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def event_lines(event: dict) -> list[str]:
    """What one stream-json event says, in short lines for the progress and the log."""
    kind = event.get("type")
    lines = []
    if kind == "system" and event.get("subtype") == "init":
        skills = event.get("skills") or event.get("slash_commands") or []
        lines.append(f"Claude Code started ({event.get('model', '')}); skills: "
                     f"{', '.join(name for name in skills if name in SKILLS) or 'none of the three'}")
    elif kind == "assistant":
        for part in (event.get("message") or {}).get("content") or []:
            if part.get("type") == "text" and str(part.get("text") or "").strip():
                lines.append(_short(part["text"]))
            elif part.get("type") == "tool_use":
                tool, args = part.get("name", ""), part.get("input") or {}
                if tool == "Bash":
                    lines.append("Running: " + _short(args.get("description") or args.get("command"), 120))
                elif tool == "Skill":
                    lines.append(f"Using the skill {args.get('skill', '')}")
                elif tool in ("Write", "Edit"):
                    lines.append(f"Writing {Path(str(args.get('file_path', ''))).name}")
                elif tool == "Read":
                    lines.append(f"Reading {Path(str(args.get('file_path', ''))).name}")
                else:
                    lines.append(f"{tool}: {_short(json.dumps(args, ensure_ascii=False), 100)}")
    elif kind == "result":
        lines.append(f"Claude Code finished ({event.get('subtype', '')}, {event.get('num_turns', 0)} turns)")
    return lines


def tokens_of(result: dict) -> dict:
    """The run's tokens as claude_cli counts them: input (with cache read and written), output, cache read, cache
    written - from every model of the run (modelUsage), else from the result's usage."""
    models = result.get("modelUsage") if isinstance(result.get("modelUsage"), dict) else {}
    if models:
        found = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
        for usage in models.values():
            if not isinstance(usage, dict):
                continue
            read, write = int(usage.get("cacheReadInputTokens") or 0), int(usage.get("cacheCreationInputTokens") or 0)
            found["input"] += int(usage.get("inputTokens") or 0) + read + write
            found["output"] += int(usage.get("outputTokens") or 0)
            found["cache_read"] += read
            found["cache_write"] += write
        return found
    usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
    read, write = int(usage.get("cache_read_input_tokens") or 0), int(usage.get("cache_creation_input_tokens") or 0)
    return {"input": int(usage.get("input_tokens") or 0) + read + write, "output": int(usage.get("output_tokens") or 0),
            "cache_read": read, "cache_write": write}


def final_answer(text: str) -> dict | None:
    """The JSON object on the last lines of Claude's answer ({"files": [...], ...}), or None."""
    for line in reversed(str(text or "").strip().splitlines()):
        line = line.strip().strip("`").strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and ("files" in data or "error" in data):
            return data
    found = re.search(r"\{[^{}]*\"(files|error)\"[^{}]*(\[[^\]]*\][^{}]*)*\}\s*$", str(text or "").strip())
    if found:
        try:
            data = json.loads(found.group(0))
            return data if isinstance(data, dict) else None
        except ValueError:
            return None
    return None


@dataclass
class SkillResult:
    skill: str
    ok: bool
    files: list[Path] = field(default_factory=list)     # The finished MP4s.
    extras: list[Path] = field(default_factory=list)    # POSTING.md, clips.json ... beside them.
    style: str = ""
    summary: str = ""
    error: str = ""
    log_tail: list[str] = field(default_factory=list)
    tokens: dict = field(default_factory=dict)
    seconds: float = 0.0
    model: str = ""
    job: Path | None = None
    imported: list[str] = field(default_factory=list)   # The sequences import_results made.
    left_out: list[str] = field(default_factory=list)   # Files the content check kept out, with the reason.

    def as_dict(self) -> dict:
        return {"skill": self.skill, "ok": self.ok, "files": [str(path) for path in self.files],
                "extras": [str(path) for path in self.extras], "style": self.style, "summary": self.summary,
                "error": self.error, "log_tail": self.log_tail, "tokens": self.tokens,
                "seconds": round(self.seconds, 1), "model": self.model, "job": str(self.job or ""),
                "imported": self.imported, "left_out": self.left_out}

    def used_lines(self) -> list[str]:
        """"What Vidu used" for this run: the skill, its style, the time, the tokens, what came in."""
        info = SKILLS.get(self.skill)
        minutes, seconds = divmod(int(round(self.seconds)), 60)
        lines = ["What Vidu used:",
                 f"- The skill: {info.title if info else self.skill}, run by Claude Code ({self.model or 'opus'}) on "
                 "your Claude plan."]
        if self.style:
            lines.append(f"- Its style: {self.style}.")
        lines.append(f"- Time: {minutes} min {seconds} s.")
        spent = self.tokens or {}
        lines.append(f"- Tokens: {int(spent.get('input', 0)):,} read ({int(spent.get('cache_read', 0)):,} of them "
                     f"from the cache), {int(spent.get('output', 0)):,} written.")
        if self.ok:
            lines.append(f"- Made: {', '.join(path.name for path in self.files)}"
                         + (f" (also {', '.join(path.name for path in self.extras)})" if self.extras else "") + ".")
        else:
            lines.append(f"- Not finished: {self.error}")
        if self.imported:
            lines.append(f"- New sequence(s): {', '.join(self.imported)}.")
        for item in self.left_out:
            lines.append(f"- Left out: {item}")
        return lines


def _collect(answer: dict | None, skill: str, job: Path, data_dir, started: float) -> tuple[list[Path], list[Path]]:
    """(the finished MP4s, the extra files): the ones the answer names, else the skill's usual places."""
    answer = answer or {}
    files = [Path(str(item)) for item in answer.get("files") or [] if str(item).strip()]
    files = [path for path in files if path.suffix.lower() == ".mp4" and path.is_file()]
    extras = [Path(str(item)) for item in answer.get("extras") or [] if str(item).strip()]
    extras = [path for path in extras if path.is_file()]
    if not files:  # The skills' own places: final.mp4 (ai-video-editor), renders/ (faceless), StreamClips/ (clips).
        roots = [job] + ([work_dir(data_dir) / "StreamClips"] if skill == "stream-clips" else [])
        found = []
        for root in roots:
            if not root.is_dir():
                continue
            for path in root.rglob("*.mp4"):
                try:
                    fresh = path.stat().st_mtime >= started - 1
                except OSError:
                    continue
                if not fresh or path.name.lower() in ("selftest.mp4", "cut.mp4") or path.parent == job:
                    continue
                if skill == "ai-video-editor" and path.name.lower() != "final.mp4":
                    continue
                if skill == "faceless-shorts" and path.parent.name != "renders":
                    continue
                found.append(path)
        files = sorted(found)
    if not extras:
        for path in files:
            for name in ("POSTING.md", "clips.json"):
                extra = path.parent / name
                if extra.is_file() and extra not in extras:
                    extras.append(extra)
    return files, extras


def run(skill: str, request: str, *, inputs=(), data_dir, progress=None, cancel=None,
        timeout: float = DEFAULT_TIMEOUT_S, model: str = DEFAULT_MODEL, exe=None, source=None,
        popen=None) -> SkillResult:
    """Run ``skill`` through Claude Code in a fresh job folder and return its result.

    ``request``: the task in words (video_edit / faceless_short / stream_clips build it); "{job}" in it becomes the
    job folder. ``inputs``: files copied into the job folder first (the video to edit: the skill writes next to
    it). ``progress(line)``: a short line for each step Claude takes. ``cancel``: a threading.Event; set, it ends
    the whole process tree. ``timeout``: seconds. ``exe``: claude.exe (found as claude_cli finds it when None) or a
    command list (a stand-in in tests). A run that does not finish raises SkillError with the last log lines."""
    import proc_guard
    from engines import kill_tree
    info = skill_info(skill)
    data_dir = Path(data_dir)
    if not installed(data_dir, info.name):
        state = install(data_dir, source, names=[info.name]).get(info.name, "")
        if not installed(data_dir, info.name):
            raise SkillError(f"The {info.title} skill is not installed ({state}). Put its zip in "
                             f"{source_dir(data_dir, source)} or choose that folder in the setting.")
    if exe is None:
        import claude_cli
        exe = claude_cli.find_executable()
        claude_cli.sign_in_problem(exe)
    ensure_python(data_dir)
    work = work_dir(data_dir)
    job = work / "jobs" / f"{time.strftime('%Y%m%d-%H%M%S')}-{info.name}"
    number = 2
    while job.exists():
        job = job.with_name(f"{job.name.rsplit('~', 1)[0]}~{number}")
        number += 1
    job.mkdir(parents=True)
    copied = []
    for item in inputs or ():
        source_file = Path(item)
        if not source_file.is_file():
            raise SkillError(f"The file {source_file} was not found, so the skill was not started.")
        target = job / source_file.name
        shutil.copy2(source_file, target)
        copied.append(target)
    text = request_text(info.name, request.replace("{job}", str(job)), job)
    for original, copy in zip(inputs or (), copied):
        text = text.replace(str(Path(original)), str(copy))
    (job / "request.txt").write_text(text, encoding="utf-8")
    log_path, events_path = job / "log.txt", job / "events.jsonl"
    lines: list[str] = []
    holder: dict = {}

    def say(line: str) -> None:
        lines.append(line)
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"[{time.strftime('%H:%M:%S')}] {line}\n")
        if progress is not None:
            try:
                progress(line)
            except Exception:  # noqa: BLE001 - a progress display must never stop the run
                pass

    started_wall = time.time()
    started = time.monotonic()
    say(f"Job folder: {job}")
    start = popen or proc_guard.popen
    try:
        process = start(command(exe, model, work), cwd=str(job), env=child_env(data_dir), stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        creationflags=NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    except OSError as error:
        raise SkillError(f"Claude Code could not be started ({error}).") from error

    def feed():
        try:
            process.stdin.write(text.encode("utf-8"))
            process.stdin.close()
        except (OSError, ValueError):
            pass

    def read():
        with open(events_path, "ab") as events:
            for raw in iter(process.stdout.readline, b""):
                events.write(raw)
                events.flush()
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    say(_short(line, 200))
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "result":
                    holder["result"] = event
                for piece in event_lines(event):
                    say(piece)

    threading.Thread(target=feed, name="skill-runner-in", daemon=True).start()
    reader = threading.Thread(target=read, name="skill-runner-out", daemon=True)
    reader.start()
    deadline = started + float(timeout)
    stopped = ""
    try:
        while process.poll() is None:
            if cancel is not None and cancel.is_set():
                kill_tree(process)
                stopped = "Stopped."
                break
            if time.monotonic() > deadline:
                kill_tree(process)
                stopped = f"The {info.title} skill ran longer than {float(timeout) / 60:g} minutes and was stopped."
                break
            time.sleep(0.2)
    finally:
        reader.join(timeout=10)
        try:
            process.stdout.close()
        except (OSError, AttributeError):
            pass
    seconds = time.monotonic() - started
    event = holder.get("result") or {}
    tokens = tokens_of(event) if event else {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
    _record(model, tokens, seconds, info)
    answer = final_answer(event.get("result", "")) if event else None
    result = SkillResult(info.name, False, tokens=tokens, seconds=seconds, model=model, job=job,
                         style=str((answer or {}).get("style") or ""), summary=str((answer or {}).get("summary") or ""))
    if stopped:
        say(stopped)
        result.error, result.log_tail = stopped, lines[-LOG_TAIL:]
        if stopped == "Stopped.":
            raise InterruptedError(stopped)
        # The time cap can come while Claude only checks a video that is already made (IMG_7232, 21 Nov 2026:
        # final.mp4 was written, the cap came during the frame check): keep a finished, readable video.
        files = [path for path in _collect(None, info.name, job, data_dir, started_wall)[0] if _readable(path)]
        if not files:
            raise SkillError(_failure_words(result))
        result.ok, result.files, result.error = True, files, ""
        result.extras = _collect({"files": [str(path) for path in files]}, info.name, job, data_dir,
                                 started_wall)[1]
        result.summary = (f"{stopped} The video was already made, so it is kept; the skill's last check of it may "
                          "not have run.")
        say(f"Kept after the time cap: {', '.join(str(path) for path in files)}")
        (job / "result.json").write_text(json.dumps(result.as_dict(), indent=1, ensure_ascii=False),
                                         encoding="utf-8")
        return result
    if not event or event.get("is_error") or str(event.get("subtype") or "success") != "success":
        detail = str(event.get("result") or event.get("subtype") or "") if event else ""
        if detail:
            try:
                import claude_cli
                detail = str(claude_cli.cli_error(detail, process.returncode))
            except Exception:  # noqa: BLE001 - the plain detail then
                pass
        result.error = detail or f"Claude Code stopped (exit code {process.returncode}) without finishing."
        result.log_tail = lines[-LOG_TAIL:]
        raise SkillError(_failure_words(result))
    files, extras = _collect(answer, info.name, job, data_dir, started_wall)
    if not files:
        said = str((answer or {}).get("error") or "")
        result.error = (f"The skill did not make a video{': ' + said if said else ''}."
                        if said or answer is not None else "The skill ended without naming a finished video.")
        result.log_tail = lines[-LOG_TAIL:]
        raise SkillError(_failure_words(result))
    result.ok, result.files, result.extras = True, files, extras
    say(f"Finished: {', '.join(str(path) for path in files)}")
    (job / "result.json").write_text(json.dumps(result.as_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
    return result


def _readable(path: Path) -> bool:
    """Whether ``path`` is a whole video (a file still being written has no index and does not probe)."""
    try:
        from media_engine import probe_media
        return probe_media(path).duration_ms > 0
    except Exception:  # noqa: BLE001 - not readable
        return False


def _failure_words(result: SkillResult) -> str:
    tail = "\n".join(f"  {line}" for line in result.log_tail)
    return (f"{SKILLS[result.skill].title}: {result.error}\nThe last lines of its log ({result.job / 'log.txt'}):\n"
            f"{tail}")


def _record(model: str, tokens: dict, seconds: float, info: SkillInfo) -> None:
    """The run's tokens into the meter of the edit now running (ai_providers.metering), as one request."""
    try:
        from ai_providers import purpose, record_request
        with purpose(f"the {info.name} skill"):
            record_request(PROVIDER_ID, model, tokens, seconds)
    except Exception:  # noqa: BLE001 - counting never stops a finished run
        pass


# ----------------------------------------------------------------------------- the three skills
def video_edit(video, words: str = "", *, data_dir, **options) -> SkillResult:
    """ai-video-editor on a COPY of ``video`` (it writes <name>_edit next to the video: in the job folder)."""
    video = Path(video)
    return run("ai-video-editor", video_edit_task(video, words), inputs=[video], data_dir=data_dir, **options)


def faceless_short(topic: str, style: str = "", words: str = "", *, data_dir, seconds: int = 30,
                   **options) -> SkillResult:
    """faceless-shorts: a narrated Short about ``topic`` (``style``: deep-dive, night-file, inside-out, stick-story,
    paper-atlas, tall-tale or "" for the skill's choice); the project is made in the job folder."""
    if not str(topic or "").strip():
        raise ValueError("Say what the Short is about (the topic).")
    return run("faceless-shorts", faceless_short_task(topic, style, words, seconds, Path("{job}")),
               data_dir=data_dir, **options)


def stream_clips(topic: str = "", links=(), count: int = 1, words: str = "", *, data_dir, **options) -> SkillResult:
    """stream-clips: ``count`` vertical clips from ``links`` (or the biggest streams it finds for ``topic``)."""
    if not str(topic or "").strip() and not links:
        raise ValueError("Give a topic or the links of the streams to clip.")
    return run("stream-clips", stream_clips_task(topic, links, count, words), data_dir=data_dir, **options)


DEFAULT_CLIPS = 3  # Stream Clips' own default when the words name no number.


def run_route(route, *, data_dir, video=None, **options) -> SkillResult:
    """The skill a Vidu chat line (or a Vidu Skills menu box) asked for: ``route`` is edit_brief.SkillRoute;
    ``video`` the file of the video on the timeline (for "this video" and the AI Video Editor without a file)."""
    skill = skill_info(route.skill).name
    if skill == "faceless-shorts":
        return faceless_short(route.topic or route.words, route.style, route.words, data_dir=data_dir,
                              seconds=route.seconds or 30, **options)
    if skill == "stream-clips":
        links = [*route.links, *route.files]
        if route.this_video and video is not None:
            links.append(str(video))
        return stream_clips(route.topic, links, route.count or DEFAULT_CLIPS, route.words, data_dir=data_dir,
                            **options)
    target = route.files[0] if route.files else video
    if target is None:
        raise ValueError("Say which video to edit: there is no video on the timeline.")
    return video_edit(target, route.words, data_dir=data_dir, **options)


# ----------------------------------------------------------------------------- into Cutroom
def _unique_name(project, name: str) -> str:
    name = (name.strip() or "Skill video")[:80]
    taken = set(project.sequence_names)
    if name not in taken:
        return name
    number = 2
    while f"{name[:74]} {number}" in taken:
        number += 1
    return f"{name[:74]} {number}"


def import_results(editor, paths, *, title: str = "", policy=None, probe=None) -> tuple[list[str], list[str]]:
    """Each finished video as a NEW sequence (its own size; the video on the first video track from 0), all in ONE
    undo step. The content check comes first (``policy``: a content_policy.ContentPolicy; a held or blocked file is
    left out). Returns (the new sequences' names, the files left out with the reason). The open sequence stays as it
    was; the last new sequence becomes the open one."""
    import command_layer
    if probe is None:
        from media_engine import probe_media as probe
    ready, left_out = [], []
    for item in paths or ():
        path = Path(item)
        if policy is not None:
            verdict = policy.check_file(path, media_type="Video")
            if not verdict.usable:
                left_out.append(f"{path.name}: the content check {verdict.status} it")
                continue
        ready.append((path, probe(path)))
    if not ready:
        return [], left_out
    made: list[str] = []
    revision = editor.revision
    try:
        with command_layer.group(editor, f"{title or 'Skill'}: new sequence(s)"), command_layer.source(editor, "skill"):
            for path, source in ready:
                source_id = editor.add_source(source)
                fps = getattr(source, "fps", 0) or 0
                rate = int(round(fps)) if fps and abs(fps - round(fps)) < 0.01 else None
                name = _unique_name(editor.project, f"{title} - {path.stem}" if title else path.stem)
                editor.add_sequence(name, width=source.width or None, height=source.height or None, fps=rate,
                                    switch=True)
                track = next(track.id for track in editor.project.tracks if track.kind == "Video")
                editor.add_clip(source_id, track, 0)
                made.append(name)
    except Exception:
        if editor.revision != revision:
            editor.discard_last_step()
        raise
    return made, left_out


def import_result(editor, result: SkillResult, *, policy=None, probe=None) -> SkillResult:
    """import_results for a SkillResult: fills result.imported / result.left_out (for its "What Vidu used")."""
    info = SKILLS.get(result.skill)
    title = info.title.split(" (")[0] if info else result.skill
    made, left_out = import_results(editor, result.files, title=title, policy=policy, probe=probe)
    result.imported, result.left_out = made, left_out
    return result


__all__ = ["DEFAULT_SOURCE", "SKILLS", "SkillError", "SkillResult", "command", "faceless_short", "final_answer",
           "import_result", "import_results", "install", "installed", "request_text", "run", "run_route",
           "save_source", "skill_info", "stream_clips", "tokens_of", "video_edit"]
