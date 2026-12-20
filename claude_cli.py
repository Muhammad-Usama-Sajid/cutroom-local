"""Claude through the Claude Code CLI, under the owner's own Claude subscription (owner's decision 71, 17 Nov 2026:
Claude is used through the CLI, not the API; Qwen in Ollama stays the default and the owner picks "Claude (CLI)"
himself in Auto Edit > Model Settings).

How a request runs (flags checked against `claude --help` of Claude Code 2.1.326 on the owner's PC, 17 Nov 2026):

  claude.exe -p --output-format json --model <model> --tools "" --permission-prompts none --safe-mode
             --strict-mcp-config --no-session-persistence --disable-slash-commands --system-prompt=<system text>

  -p                        one answer, then the program ends; the request is written to its stdin (UTF-8)
  --output-format json      one JSON result: {"type": "result", "is_error", "result": the answer's text, "usage"}
  --tools ""                no tools at all: Claude can only write an answer (it cannot run or read anything);
                            with frames: --tools Read and nothing else - the frames are copied into the empty
                            folder it runs in, and with --permission-prompts none its file tools stay inside that
                            folder (the owner, 17 Nov 2026: Claude (CLI) chosen, so Claude itself looks at the
                            pictures, not Qwen)
  --permission-prompts none nothing waits for a person; anything that would ask is refused
  --safe-mode               none of the owner's own Claude Code customisations (CLAUDE.md, hooks, skills, MCP
                            servers, plugins); sign-in, models and permissions work as normal
  --strict-mcp-config       no MCP servers (none is given)
  --no-session-persistence  the request is not saved as a Claude Code session
  --disable-slash-commands  a request that starts with "/" is text, not a command
  --system-prompt=...       Cutroom's system text in place of Claude Code's own (a coding agent's). When the whole
                            command line would pass Windows' limit (32 767 characters) the system text goes first
                            in the request instead, and a short system text points at it.

The program runs in an empty temporary folder, with no window, through proc_guard (it ends with Cutroom), and with
ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN taken out of its environment: Claude Code then signs in with the owner's
Claude account, never with an API key that would bill each request. Before the first request of a run Cutroom
reads `claude auth status --json` (no request is sent): not signed in, or signed in with an API key, is refused
in words. The answer must be one JSON object following the schema (the schema is written into the request); it is
checked here (schema_problems), and a wrong answer is sent back once with the problems to be put right. The
planner checks the plan again in any case, as for every provider. complete_text sends the same request with no
form and gives the answer as plain text (a story's whole HTML page: story_maker), its tokens counted the same way.

Errors are sentences for the owner: Claude Code not installed, not signed in, the subscription's usage limit,
Anthropic busy, no answer in time. None of them falls back to another model by itself. Cancel ends the program at
once (InterruptedError, as the other providers). Pictures are not sent: Claude Code reads a picture only through
its file tool, which is off here, so a request with pictures is refused before anything is sent.

Money: the subscription has no price per request. The provider leaves the PC (leaves_pc), so the owner's one-time
consent is asked before the first request, a Local video never uses it, and every request still goes through the
video's budget guard (ai_budget.GuardedProvider) - which counts it at $0, because Cutroom's price table has no
"claude_cli" row (ai_budget.price_for: a provider without prices costs nothing). Claude Code's own
"total_cost_usd" is what the request would cost on the API; it is not money spent and is not counted.

Usage (the owner, 20 Nov 2026, decision 83): each request's tokens (input, output, cached read / written), model
and time go into the edit's meter (ai_providers.metering), and a small question (ai_providers.purpose(...,
light=True): reading his words, the outline and closed choices, repairs) runs on the lighter model (sonnet) when
Opus is chosen; the design and the review keep the chosen model. The frames' line goes after the prompt, so a
prompt that starts with the same text (the tool manual) can be read from Anthropic's prompt cache.

Where Claude Code is looked for (find_executable; read-only checks): the path typed in Model Settings > Address,
then `claude` on PATH (the npm shim claude.cmd is never run itself - a .cmd goes through cmd.exe, which would read
characters of the system text on the command line as commands - but the native claude.exe it starts, beside it in
node_modules), the native installer's %USERPROFILE%\\.local\\bin\\claude.exe, npm's
%APPDATA%\\npm\\node_modules\\@anthropic-ai\\claude-code\\bin\\claude.exe, and the VS Code extension's
resources\\native-binary\\claude.exe (the newest version first).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

import proc_guard
from ai_providers import (PROVIDERS, Provider, ProviderError, ProviderInfo, parse_json, record_request,
                          request_model)

PROVIDER_ID = "claude_cli"
DEFAULT_MODEL = "opus"
# The model names `claude --help` gives as aliases for the latest model of each kind (a full model name works too).
MODELS = ("opus", "sonnet", "fable")
# The row ai_providers.PROVIDERS holds for this provider (the same values; this one is used until it is registered).
INFO = PROVIDERS.get(PROVIDER_ID) or ProviderInfo(
    PROVIDER_ID, "Claude (CLI, your Claude subscription)", True, False, "", DEFAULT_MODEL,
    "Uses Claude Code on this PC with your Claude subscription: no API key, and no price per request (it counts "
    "toward your subscription's usage limit). Sends the transcript text and a project summary to Anthropic; never "
    "your media. Address: empty finds Claude Code by itself, or type the path of claude.exe.")

ARG_LIMIT = 30000          # Characters of the command line, below Windows' 32 767.
STATUS_TIMEOUT_S = 30.0    # `claude auth status`: it reads the sign-in on this PC.
PROGRESS_EVERY_S = 5.0     # How often the planner hears "the model is working" while Claude Code writes.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# Left out of Claude Code's environment: with an API key there it would bill the API, not the subscription.
# CLAUDECODE: set when Cutroom itself was started from a Claude Code session; the child is a session of its own.
DROPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE")
# complete_text writes a whole page (a story is often 60-90 kB): the most output tokens it may use. At Claude Code's
# default a 91 kB Storybook page was cut off and only its tail came back (28 Nov 2026). Claude Code lowers a value
# above the model's own cap to that cap; an owner's own CLAUDE_CODE_MAX_OUTPUT_TOKENS is kept.
OUTPUT_TOKENS_ENV = "CLAUDE_CODE_MAX_OUTPUT_TOKENS"
PAGE_OUTPUT_TOKENS = 64000
SHORT_SYSTEM = ("Follow the instructions between <instructions> and </instructions> at the start of the message "
                "exactly. Answer with one JSON object only.")
NPM_EXE = Path("node_modules") / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
INSTALL_WORDS = ("Claude Code is not installed on this PC, so nothing was sent. Install it from claude.com/code "
                 "(or in a terminal: npm install -g @anthropic-ai/claude-code), sign in once by running claude, "
                 "then try again. Or choose Qwen (Ollama) in Auto Edit > Model Settings.")
SIGN_IN_WORDS = ("Claude Code on this PC is not signed in, so nothing was sent. Open a terminal, run claude and "
                 "sign in with your Claude account (type /login), then try again.")
API_KEY_WORDS = ("Claude Code on this PC is signed in with an API key ({method}), not with your Claude "
                 "subscription, so each request would be billed to that key outside this video's budget. Nothing "
                 "was sent. Run claude in a terminal and sign in with your Claude account (/login), or choose "
                 "'Claude (Anthropic, your API key)', whose cost Cutroom counts.")

# Executables whose sign-in was checked in this run (the first request of a run checks it once).
_SIGNED_IN: set[str] = set()
_SIGNED_IN_LOCK = threading.Lock()


# ----------------------------------------------------------------------------- finding Claude Code
def _version_key(folder: Path) -> tuple:
    """(1, 2, 3) of "anthropic.claude-code-1.2.3-win32-x64", for the newest extension first."""
    found = re.search(r"claude-code-(\d+(?:\.\d+)*)", folder.name)
    return tuple(int(part) for part in found.group(1).split(".")) if found else ()


def candidates(environ=None, which=shutil.which) -> list[Path]:
    """The places Claude Code's claude.exe may be, in the order they are tried (see the module's text)."""
    environ = os.environ if environ is None else environ
    places: list[Path] = []
    found = which("claude")
    if found:
        path = Path(found)
        places.append(path if path.suffix.lower() == ".exe" else path.parent / NPM_EXE)
    home, roaming = environ.get("USERPROFILE", ""), environ.get("APPDATA", "")
    if home:
        places.append(Path(home) / ".local" / "bin" / "claude.exe")
    if roaming:
        places.append(Path(roaming) / "npm" / NPM_EXE)
    if home:
        extensions = Path(home) / ".vscode" / "extensions"
        try:
            folders = sorted(extensions.glob("anthropic.claude-code-*"), key=_version_key, reverse=True)
        except OSError:
            folders = []
        places.extend(folder / "resources" / "native-binary" / "claude.exe" for folder in folders)
    return places


def find_executable(explicit: str = "", *, environ=None, which=shutil.which) -> str:
    """The path of claude.exe. ``explicit``: the path typed in Model Settings (a file, or the folder that holds
    claude.exe). ProviderError in words when there is none."""
    explicit = (explicit or "").strip().strip('"')
    if explicit:
        path = Path(explicit)
        if path.is_dir():
            path = path / "claude.exe"
        if path.is_file() and path.suffix.lower() == ".exe":
            return str(path)
        raise ProviderError(f"Claude Code was not found at the address in Auto Edit > Model Settings ({explicit}). "
                            "Leave it empty to let Cutroom find Claude Code, or type the full path of claude.exe.")
    for path in candidates(environ, which):
        if path.is_file():
            return str(path)
    raise ProviderError(INSTALL_WORDS)


def child_env(environ=None) -> dict:
    """Claude Code's environment: Cutroom's, without an API key (DROPPED_ENV)."""
    environ = os.environ if environ is None else environ
    return {key: value for key, value in environ.items() if key.upper() not in DROPPED_ENV}


# ----------------------------------------------------------------------------- the command line and the request
def build_command(exe: str, model: str, system: str, *, read: bool = False) -> tuple[list[str], str]:
    """(the command line, the text that goes before the request on stdin - "" when the system text fits on the
    command line). ``read``: the Read tool only (the frames in its own folder), else no tool at all."""
    # --verbose: the answer comes as the list of all messages, so a long answer Claude Code continued in a second
    # message is read whole (_assistant_text), not only its last part.
    base = [exe, "-p", "--output-format", "json", "--verbose", "--model", model, "--tools", "Read" if read else "",
            "--permission-prompts", "none", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
            "--disable-slash-commands"]
    command = base + [f"--system-prompt={system}"]
    if len(subprocess.list2cmdline(command)) <= ARG_LIMIT:
        return command, ""
    return base + [f"--system-prompt={SHORT_SYSTEM}"], f"<instructions>\n{system}\n</instructions>\n\n"


def request_text(prompt: str, schema: dict, name: str = "plan") -> str:
    """The request: the prompt, then the form the answer must have (one JSON object following the schema)."""
    return (f"{prompt}\n\nAnswer with one JSON object only - no words before or after it and no code fence. It "
            f"must follow this JSON schema (\"{name}\"):\n{json.dumps(schema, ensure_ascii=False)}")


MAX_FRAMES = 8           # As the other providers: at most 8 pictures in a request.
FRAME_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")


def frame_names(images) -> list[tuple[Path, str]]:
    """(source file, the name it gets in Claude's folder) for each picture, in order: frame_01.jpg ..."""
    found = []
    for number, image in enumerate(list(images or ())[:MAX_FRAMES], 1):
        source = Path(image)
        suffix = source.suffix.lower() if source.suffix.lower() in FRAME_SUFFIXES else ".jpg"
        found.append((source, f"frame_{number:02d}{suffix}"))
    return found


def frames_text(names) -> str:
    """The words that ask Claude to look at the frames before it answers."""
    listed = ", ".join(name for _source, name in names)
    return (f"Before you answer, look at each of these {len(names)} picture files in the current folder with the "
            f"Read tool, in order: {listed}. They are frames of the video, in the order the request lists them.")


def repair_text(prompt: str, schema: dict, name: str, answer: str, problems: list[str]) -> str:
    """The one correction request: the same request, the answer that was wrong and what was wrong with it."""
    listed = "\n".join(f"- {problem}" for problem in problems[:20])
    return (f"{request_text(prompt, schema, name)}\n\nYour earlier answer did not follow the schema:\n{answer[:20000]}"
            f"\n\nWhat was wrong:\n{listed}\n\nWrite the whole answer again as one JSON object that follows the "
            "schema.")


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def _is_type(value, kind: str) -> bool:
    if kind == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    expected = _TYPES.get(kind)
    return True if expected is None else isinstance(value, expected)


def schema_problems(value, schema, where: str = "$") -> list[str]:
    """What in ``value`` does not follow ``schema``, in words ([]: it follows it). The keywords Cutroom's schemas
    use: type, enum, const, required, properties, additionalProperties false, items, anyOf / oneOf."""
    if not isinstance(schema, dict):
        return []
    for keyword in ("anyOf", "oneOf"):
        if isinstance(schema.get(keyword), list) and schema[keyword]:
            if not any(not schema_problems(value, option, where) for option in schema[keyword]):
                return [f"{where} matches none of the allowed forms"]
    kinds = schema.get("type")
    if kinds is not None:
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if not any(_is_type(value, kind) for kind in kinds):
            return [f"{where} should be {' or '.join(map(str, kinds))}, not {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{where} should be one of {schema['enum']}, not {value!r}"]
    if "const" in schema and value != schema["const"]:
        return [f"{where} should be {schema['const']!r}"]
    problems: list[str] = []
    if isinstance(value, dict):
        properties = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        problems += [f"{where}.{key} is missing" for key in schema.get("required") or [] if key not in value]
        for key, item in value.items():
            if key in properties:
                problems += schema_problems(item, properties[key], f"{where}.{key}")
            elif schema.get("additionalProperties") is False:
                problems.append(f"{where}.{key} is not allowed")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            problems += schema_problems(item, schema["items"], f"{where}[{index}]")
    return problems


# ----------------------------------------------------------------------------- Claude Code's answer
_LIMIT = re.compile(r"usage limit|limit reached|hit your (\w+ )?limit|limit will reset|out of (extra )?usage")
_SIGNED_OUT = ("not logged in", "/login", "invalid api key", "please log in", "oauth token has expired",
               "authentication_error", "authentication failed")
_BUSY = re.compile(r"overloaded|rate[ _]limit|temporarily unavailable|\b(500|502|503|529)\b")


def _reset_words(detail: str) -> str:
    """" (it resets at 15:00)" when Claude Code said when the limit resets, else ""."""
    epoch = re.search(r"\|(\d{10})\b", detail)
    if epoch:
        return f" (it resets at {time.strftime('%H:%M', time.localtime(int(epoch.group(1))))})"
    said = re.search(r"resets?\s+(at\s+)?([^.\n|·∙]+)", detail, re.IGNORECASE)
    return f" (it resets {said.group(2).strip()})" if said else ""


def cli_error(detail: str, code=None) -> ProviderError:
    """Claude Code's error (``detail``: what it said; ``code``: its exit code) as a sentence for the owner."""
    detail = (detail or "").strip()
    lower = detail.lower()
    if any(words in lower for words in _SIGNED_OUT):
        return ProviderError(SIGN_IN_WORDS)
    if _LIMIT.search(lower) and not re.search(r"rate[ _]limit", lower):
        return ProviderError(f"Your Claude subscription's usage limit is reached{_reset_words(detail)}, so Claude "
                             "did not answer and nothing was changed. Wait until it resets, or choose Qwen (Ollama) "
                             "for this video in Auto Edit > Model Settings.")
    if _BUSY.search(lower):
        return ProviderError("Anthropic's service is busy just now. Try again in a minute.", retryable=True)
    if not detail:
        return ProviderError(f"Claude Code stopped (exit code {code}) without an answer. Run claude in a terminal "
                             "to see whether it works, then try again.", retryable=True)
    return ProviderError(f"Claude Code could not answer: {detail[:400]}")


def _json_result(text: str):
    """Claude Code's JSON result in its stdout (one object; a list of messages ends with the result), or None."""
    text = (text or "").strip()
    pieces = [text] + [line for line in reversed(text.splitlines()) if line.strip().startswith(("{", "["))]
    for piece in pieces:
        try:
            data = json.loads(piece)
        except ValueError:
            continue
        if isinstance(data, list):
            data = next((item for item in reversed(data) if isinstance(item, dict)
                         and item.get("type") == "result"), None)
        if isinstance(data, dict):
            return data
    return None


def _assistant_text(text: str) -> str:
    """All the answer's text, in order, from Claude Code's list of messages (--verbose): a long answer that reached
    the output limit is continued in a new message, and the result holds only that last part (1 Dec 2026: two
    story pages came back as their last 3-4 kB, the first starting inside a line). "" when there is no list."""
    text = (text or "").strip()
    for piece in [text] + [line for line in reversed(text.splitlines()) if line.strip().startswith("[")]:
        try:
            data = json.loads(piece)
        except ValueError:
            continue
        if not isinstance(data, list):
            return ""
        parts = []
        for item in data:
            message = item.get("message") if isinstance(item, dict) and item.get("type") == "assistant" else None
            blocks = message.get("content") if isinstance(message, dict) else None
            for block in blocks if isinstance(blocks, list) else ():
                if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                    parts.append(block["text"])
        return "".join(parts)
    return ""


def read_result(stdout: bytes, stderr: bytes, code) -> tuple[object, dict]:
    """(the answer - its text, or the object Claude Code already checked - and its tokens {"input", "output"})."""
    out = (stdout or b"").decode("utf-8", "replace")
    err = (stderr or b"").decode("utf-8", "replace")
    data = _json_result(out)
    if data is None:
        raise cli_error(err.strip() or out.strip(), code)
    if data.get("is_error") or str(data.get("subtype") or "success") != "success":
        said = data.get("result") or data.get("error") or err or data.get("subtype")
        raise cli_error(str(said or ""), code)
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    tokens = {"input": sum(int(usage.get(key) or 0) for key in (
                  "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")),
              "output": int(usage.get("output_tokens") or 0),
              "cache_read": int(usage.get("cache_read_input_tokens") or 0),
              "cache_write": int(usage.get("cache_creation_input_tokens") or 0)}
    if isinstance(data.get("structured_output"), dict):
        return data["structured_output"], tokens
    answer = data.get("result")
    whole = _assistant_text(out)
    if isinstance(answer, str) and answer.strip() and len(whole) > len(answer) \
            and whole.rstrip().endswith(answer.strip()):
        answer = whole  # The result was only the last part of a continued answer.
    if not isinstance(answer, str) or not answer.strip():
        raise ProviderError("Claude Code sent an empty answer. Try again.", retryable=True)
    return answer, tokens


# ----------------------------------------------------------------------------- the provider
class ClaudeCliProvider(Provider):
    """Claude through Claude Code on this PC (see the module's text). ``endpoint``: the path of claude.exe ("" finds
    it); ``model``: an alias the CLI knows (opus, sonnet, fable) or a full model name."""

    def __init__(self, info: ProviderInfo = INFO, *, endpoint: str = "", model: str = "", key: str = ""):
        super().__init__(info, endpoint=endpoint, model=model, key=key)

    @property
    def reports_progress(self) -> bool:
        """True so the planner hands over Cancel (cancel_event): Cancel ends Claude Code at once. The progress
        heard is only "the model is working" (Claude Code's JSON answer comes whole at the end)."""
        return True

    @property
    def supports_images(self) -> bool:
        return True  # Through its Read tool, on copies in its own empty folder (frame_names).

    def executable(self) -> str:
        return find_executable(self.endpoint)

    def models(self, timeout: float = 5) -> list[str]:
        """Model Settings > Test Connection: Claude Code found and signed in with the subscription (no request is
        sent); the model names the CLI knows."""
        exe = self.executable()
        sign_in_problem(exe, timeout=max(float(timeout), STATUS_TIMEOUT_S), fresh=True)
        return list(MODELS)

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, progress=None, cancel_event=None,
                      images=None):
        self._require()
        frames = frame_names(images)
        missing = [str(source) for source, _name in frames if not source.is_file()]
        if missing:
            raise ProviderError(f"A frame for Claude is missing ({missing[0]}); nothing was sent.")
        if frames:  # After the prompt: the prompt's start (the tool manual) stays the same text and can be cached.
            prompt = f"{prompt}\n\n{frames_text(frames)}"
        exe = self.executable()
        sign_in_problem(exe)
        deadline = time.monotonic() + float(timeout)
        model = request_model(self.id, self.model)  # A lighter model for a small question (ai_providers.purpose).
        answer, usage = self._ask(exe, system, request_text(prompt, schema, name), deadline, progress, cancel_event,
                                  frames, model=model)
        value, problems, text = _checked(answer, schema)
        if problems:  # Once more with what was wrong, as a person would point it out.
            again, more = self._ask(exe, system, repair_text(prompt, schema, name, text, problems), deadline,
                                    progress, cancel_event, frames, model=model)
            usage = {key: usage[key] + more.get(key, 0) for key in usage}
            value, problems, _text = _checked(again, schema)
        # The budget guard's tokens as before; the cached ones go to the edit's meter (ai_providers.record_request).
        self.last_usage = {"input": usage["input"], "output": usage["output"]}
        if problems:
            raise ProviderError("Claude's answer did not follow the form Cutroom asked for, even after one "
                                f"correction ({'; '.join(problems[:3])}). Try again.", retryable=True)
        return value

    def complete_text(self, system, prompt, *, timeout=600, progress=None, cancel_event=None, images=None,
                      model: str = "") -> str:
        """One answer as plain text, with no JSON form (a whole HTML page: in a JSON string it costs more and breaks
        more often). The same request as complete_json otherwise: the sign-in check, the frames read with the Read
        tool, the lighter model for a small question, Cancel and the time limit, the tokens counted the same way
        (the edit's meter through _ask; ``last_usage`` {"input", "output"} for the budget guard; ``last_tokens``
        also with the cached tokens read and written). ``model``: this request's model (default: as complete_json
        chooses it). ``progress(stage, done, total, elapsed_ms)``: as complete_json's."""
        self._require()
        frames = frame_names(images)
        missing = [str(source) for source, _name in frames if not source.is_file()]
        if missing:
            raise ProviderError(f"A frame for Claude is missing ({missing[0]}); nothing was sent.")
        if frames:
            prompt = f"{prompt}\n\n{frames_text(frames)}"
        exe = self.executable()
        sign_in_problem(exe)
        deadline = time.monotonic() + float(timeout)
        self.last_usage = self.last_tokens = None
        answer, usage = self._ask(exe, system, prompt, deadline, progress, cancel_event, frames,
                                  model=model or request_model(self.id, self.model),
                                  env={OUTPUT_TOKENS_ENV: str(PAGE_OUTPUT_TOKENS)})
        self.last_usage = {"input": usage["input"], "output": usage["output"]}
        self.last_tokens = {key: int(usage.get(key) or 0) for key in ("input", "output", "cache_read", "cache_write")}
        return answer if isinstance(answer, str) else json.dumps(answer, ensure_ascii=False)

    def _ask(self, exe: str, system: str, request: str, deadline: float, progress, cancel_event, frames=(), *,
             model: str = "", env: dict | None = None):
        """One run of Claude Code: (its answer, its tokens), recorded in the edit's meter (ai_providers.metering).
        Cancel and the time limit end the program at once. ``frames`` (frame_names): copied into its empty folder
        and read with the Read tool, the only tool it has. ``model``: this request's model (default: the chosen).
        ``env``: settings added to its environment when the owner has not set them himself."""
        model = model or self.model
        started = time.monotonic()
        answer, tokens = self._run(exe, model, system, request, deadline, progress, cancel_event, frames, env=env)
        record_request(self.id, model, tokens, time.monotonic() - started)
        return answer, tokens

    def _run(self, exe: str, model: str, system: str, request: str, deadline: float, progress, cancel_event,
             frames=(), *, env: dict | None = None):
        command, before = build_command(exe, model, system, read=bool(frames))
        data = (before + request).encode("utf-8")
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="cutroom-claude-", ignore_cleanup_errors=True) as folder:
            for source, name in frames:
                shutil.copyfile(source, Path(folder) / name)
            try:
                environment = child_env()
                for key, value in (env or {}).items():
                    environment.setdefault(key, value)
                process = proc_guard.popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, cwd=folder, env=environment,
                                           creationflags=NO_WINDOW)
            except OSError as error:
                raise ProviderError(f"Claude Code could not be started ({error}). {INSTALL_WORDS}") from error
            holder: dict = {}

            def talk():
                try:
                    holder["out"] = process.communicate(data)
                except Exception as error:  # noqa: BLE001 - handed to the waiting thread
                    holder["error"] = error

            talker = threading.Thread(target=talk, name="cutroom-claude-cli", daemon=True)
            talker.start()
            heard = started
            while True:
                talker.join(0.25)
                if not talker.is_alive():
                    break
                now = time.monotonic()
                if cancel_event is not None and cancel_event.is_set():
                    _end(process, talker)
                    raise InterruptedError("Stopped.")
                if now > deadline:
                    _end(process, talker)
                    minutes = max(1, round((now - started) / 60))
                    raise ProviderError(f"Claude (CLI) did not answer within {minutes} minute"
                                        f"{'' if minutes == 1 else 's'}, so it was stopped and nothing was changed. "
                                        "Try again, or plan a shorter part of the video.", retryable=True)
                if progress is not None and now - heard >= PROGRESS_EVERY_S:
                    heard = now
                    progress("working", 0, 0, int((now - started) * 1000))
        if "error" in holder:
            raise ProviderError(f"Claude Code's answer could not be read ({holder['error']}).", retryable=True)
        stdout, stderr = holder.get("out") or (b"", b"")
        return read_result(stdout, stderr, getattr(process, "returncode", None))


def _end(process, talker: threading.Thread) -> None:
    try:
        process.kill()
    except OSError:
        pass  # It ended by itself meanwhile.
    talker.join(5)


def _checked(answer, schema) -> tuple[object, list[str], str]:
    """(the JSON object, what does not follow the schema, the answer's text for a correction)."""
    if isinstance(answer, dict):
        return answer, schema_problems(answer, schema), json.dumps(answer, ensure_ascii=False)
    try:
        value = parse_json(answer)
    except ProviderError as error:
        return None, [str(error)], str(answer)
    return value, schema_problems(value, schema), str(answer)


def sign_in_problem(exe: str, *, timeout: float = STATUS_TIMEOUT_S, fresh: bool = False) -> None:
    """Raise ProviderError when `claude auth status --json` says Claude Code is not signed in, or signed in with an
    API key (it would bill the API). A status that cannot be read stops nothing: the request itself then says what
    is wrong. Checked once per run for each claude.exe (``fresh``: check again)."""
    with _SIGNED_IN_LOCK:
        if not fresh and exe in _SIGNED_IN:
            return
    try:
        done = proc_guard.run([exe, "auth", "status", "--json"], capture_output=True, timeout=timeout,
                              cwd=tempfile.gettempdir(), env=child_env(), creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return
    except OSError as error:
        raise ProviderError(f"Claude Code could not be started ({error}). {INSTALL_WORDS}") from error
    status = _json_result((done.stdout or b"").decode("utf-8", "replace"))
    if status is None:
        return
    if status.get("loggedIn") is False:
        raise ProviderError(SIGN_IN_WORDS)
    method = str(status.get("authMethod") or "")
    if status.get("apiKeySource") or re.search(r"api[\s_-]?key", method, re.IGNORECASE):
        raise ProviderError(API_KEY_WORDS.format(method=method or status.get("apiKeySource") or "API key"))
    if status.get("loggedIn") is True:
        with _SIGNED_IN_LOCK:
            _SIGNED_IN.add(exe)


__all__ = ["ClaudeCliProvider", "DEFAULT_MODEL", "INFO", "MODELS", "PROVIDER_ID", "build_command", "candidates",
           "child_env", "cli_error", "find_executable", "read_result", "request_text", "repair_text",
           "schema_problems", "sign_in_problem"]
