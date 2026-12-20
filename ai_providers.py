"""Model providers for Auto Edit (Continue Build Instructions section 2: "One provider interface, chosen per task";
owner decision 62: offline first; a paid provider needs the user's own key, and before its first use Cutroom shows
exactly what leaves the PC - the transcript text and a summary of the project, never media - and asks once).

Every provider answers one request - a system text, a prompt and a JSON schema - with a JSON object that follows
the schema wherever the provider can enforce it (a grammar or structured output); the planner validates the result
in any case and sends errors back for correction.

  local              Cutroom's own llama.cpp server with a downloaded GGUF model (ai_local.py installs and starts
                     it); OpenAI-compatible on 127.0.0.1
  ollama             an existing Ollama install: its streamed chat API with "format": schema, the context Cutroom
                     needs (num_ctx) and thinking off
  lmstudio           an existing LM Studio: OpenAI-compatible chat completions with a json_schema response format
  openai_compatible  any other endpoint that speaks OpenAI's chat completions (vLLM, a llama.cpp server, ...)
  claude             Anthropic's Claude with the user's key, through the official anthropic SDK (structured
                     outputs; a server-side fallback model when a request is declined)
  claude_cli         Claude through Claude Code on this PC with the owner's subscription (claude_cli.py): no key,
                     no price per request
  gemini             Google's Gemini with the user's key (generateContent with a JSON response schema)
  openai             OpenAI with the user's key (chat completions with a json_schema response format)
  none               no model: the vision task's choice on a PC without one (the face and scene detectors do the
                     work); every request is refused with a sentence

Vision (docs/PHASE_B_VISION.md section 2): ``complete_json(..., images=[jpeg paths])`` sends at most 8 pictures,
each scaled to at most 1024 pixels on its long side and sent as JPEG: Claude as image content blocks, Gemini as
inline_data, the OpenAI-compatible servers as image_url data URIs (OpenAI, LM Studio, Cutroom's own llama.cpp
server when its install has an image encoder), Ollama as the message's images. ``Provider.supports_images`` says
whether the provider and model can see; one that cannot refuses with a sentence before anything is sent. The
vision task (``AISettings.choice("vision")``) defaults by hardware (ai_local.pc_check), and frames go to a paid
provider only after their own notice (WHAT_LEAVES_FRAMES), asked once per provider.

Keys are kept by secret_store: in Windows Credential Manager ("Cutroom Local/<provider>") for the owner's own data
folder, else (no Credential Manager, or a data folder of a test) encrypted for the Windows user (DPAPI) in
<data>/ai/keys.json, the old place, whose keys move into Credential Manager once at the first read. Settings are in
<data>/ai/settings.json and each paid provider's one-time consent in <data>/ai/consent.json (frames apart from
text: "frames" in it).
"""

from __future__ import annotations

import base64
import contextlib
import contextvars
from dataclasses import dataclass
import json
import os
from pathlib import Path
import queue
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "CutroomLocal/0.6 (Auto Edit)"
# The longest answer a paid request may write (Claude's max_tokens, OpenAI's max_completion_tokens, Gemini's
# maxOutputTokens; thinking included): the budget check (ai_budget) counts a request at most at this length.
PAID_OUTPUT_CAP = 16000


class ProviderError(RuntimeError):
    """A provider could not answer; the message is safe to show. ``retryable``: worth trying again later."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


# ----------------------------------------------------------------------------- what each request is for, and its cost
# The owner, 20 Nov 2026 (decision 83): Claude requests and tokens measured per edit; a lighter Claude model for the
# small questions (reading his words, the story outline, the closed choices, repairs), Opus for the design and the
# review. The caller names a request's purpose around the call (``purpose``); Claude's providers read it, pick the
# model (request_model) and write one record per request into the meter of the edit (``metering``).
# The lighter model of each provider: `claude --help` (Claude Code 2.1.326) offers the aliases opus, sonnet, fable.
LIGHT_MODELS = {"claude_cli": "sonnet"}
HEAVY_MODELS = ("opus", "fable")   # The models a light question moves off (a model he chose lighter stays).
_PURPOSE = contextvars.ContextVar("cutroom_request_purpose", default=("", False))
_METER = contextvars.ContextVar("cutroom_usage_meter", default=None)


@contextlib.contextmanager
def purpose(what: str, *, light: bool = False):
    """The requests made inside are for ``what`` (plain words: "the edit design"); ``light``: a small question that
    a lighter model answers (LIGHT_MODELS)."""
    token = _PURPOSE.set((str(what), bool(light)))
    try:
        yield
    finally:
        _PURPOSE.reset(token)


def current_purpose() -> tuple[str, bool]:
    """(what the request now being made is for, whether it is a light question)."""
    return _PURPOSE.get()


def request_model(provider_id: str, model: str) -> str:
    """The model a request of ``provider_id`` uses now: its lighter model for a light question when the chosen
    model is a heavy one (opus, fable or a full opus name), else the chosen model."""
    _what, light = _PURPOSE.get()
    lighter = LIGHT_MODELS.get(provider_id, "")
    chosen = str(model or "")
    if light and lighter and any(name in chosen.lower() for name in HEAVY_MODELS):
        return lighter
    return chosen


class UsageMeter:
    """The requests of one edit: [{"purpose", "provider", "model", "input", "output", "cache_read", "cache_write",
    "seconds"}] ("input" counts every input token, the cached ones too)."""

    def __init__(self):
        self.records: list[dict] = []
        self._lock = threading.Lock()

    def add(self, record: dict) -> None:
        with self._lock:
            self.records.append(dict(record))

    def totals(self) -> dict:
        """{"requests", "input", "output", "cache_read", "cache_write", "seconds", "models": {model: requests}}."""
        return usage_totals(self.records)


def usage_totals(records) -> dict:
    """The sums of usage records (UsageMeter.records)."""
    found = {"requests": 0, "input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "seconds": 0.0,
             "models": {}}
    for record in records or ():
        if not isinstance(record, dict):
            continue
        found["requests"] += 1
        for key in ("input", "output", "cache_read", "cache_write"):
            found[key] += int(record.get(key) or 0)
        found["seconds"] = round(found["seconds"] + float(record.get("seconds") or 0), 1)
        model = str(record.get("model") or "")
        found["models"][model] = found["models"].get(model, 0) + 1
    return found


@contextlib.contextmanager
def metering(meter: UsageMeter):
    """Every Claude request made inside (on this thread) is written into ``meter``."""
    token = _METER.set(meter)
    try:
        yield meter
    finally:
        _METER.reset(token)


def record_request(provider_id: str, model: str, usage: dict | None, seconds: float) -> None:
    """One request's record into the meter of the edit now running (nothing without one)."""
    meter = _METER.get()
    if meter is None:
        return
    usage = usage or {}
    meter.add({"purpose": _PURPOSE.get()[0] or "a question", "provider": provider_id, "model": str(model or ""),
               "input": int(usage.get("input") or 0), "output": int(usage.get("output") or 0),
               "cache_read": int(usage.get("cache_read") or 0), "cache_write": int(usage.get("cache_write") or 0),
               "seconds": round(float(seconds), 1)})


@dataclass(frozen=True)
class ProviderInfo:
    id: str
    title: str
    leaves_pc: bool        # Sends text over the internet (needs a key and the owner's consent).
    needs_key: bool
    endpoint: str          # Default endpoint ("" for the hosted APIs, which have fixed addresses).
    model: str             # Default model.
    note: str


NO_MODEL = "none"  # The vision task's "no model" choice.
ROLE_TASK = "role:"  # The task key of a team member: "role:editor" (AISettings.choice).
RANK_TASK = "rank"   # Ranking the Shorts of a long video (owner's R18); unless chosen, the plan's choice.
PROVIDERS = {info.id: info for info in (
    ProviderInfo("local", "Cutroom local model (llama.cpp)", False, False, "http://127.0.0.1:8735/v1", "",
                 "Runs on this PC. Auto Edit > Set Up Local AI checks the PC and installs a model in one click."),
    # Qwen 3.5 4B (ollama.com/library/qwen3.5, read 14 Nov 2026): 3.3 - 4.0 GB, reads text and pictures, 256K context,
    # thinks unless "think" is false.
    ProviderInfo("ollama", "Ollama (installed separately)", False, False, "http://127.0.0.1:11434", "qwen3.5:4b",
                 "Uses models you already have in Ollama, so nothing is downloaded twice."),
    ProviderInfo("lmstudio", "LM Studio (installed separately)", False, False, "http://127.0.0.1:1234/v1", "",
                 "Uses the model loaded in LM Studio's local server."),
    ProviderInfo("openai_compatible", "Other OpenAI-compatible server", False, False, "http://127.0.0.1:8080/v1", "",
                 "Any server that speaks OpenAI's chat completions; a key only if it asks for one."),
    ProviderInfo("claude", "Claude (Anthropic, your API key)", True, True, "", "claude-opus-5-5",
                 "Sends the transcript text and a project summary to Anthropic; never your media."),
    # Claude Code on this PC with the owner's Claude subscription (decision 71, claude_cli.py): no key, $0 a request.
    ProviderInfo("claude_cli", "Claude (CLI, your Claude subscription)", True, False, "", "opus",
                 "Uses Claude Code on this PC with your Claude subscription: no API key, and no price per request (it "
                 "counts toward your subscription's usage limit). Sends the transcript text and a project summary to "
                 "Anthropic; never your media. Address: empty finds Claude Code by itself, or type the path of "
                 "claude.exe."),
    ProviderInfo("gemini", "Gemini (Google, your API key)", True, True, "", "gemini-flash-latest",
                 "Sends the transcript text and a project summary to Google; never your media."),
    ProviderInfo("openai", "OpenAI (your API key)", True, True, "https://api.openai.com/v1", "gpt-5-mini",
                 "Sends the transcript text and a project summary to OpenAI; never your media."),
    ProviderInfo(NO_MODEL, "No model (vision off)", False, False, "", "",
                 "Nothing is asked of a model: Cutroom's face and scene detectors do the work on this PC."),
)}

WHAT_LEAVES = ("What leaves this PC: the text of the transcript (with times), the words of the titles and captions "
               "on the timeline, the sequence's name, the names and lengths of the clips, the media file names, "
               "tracks and markers of the open sequence, the goal you chose, your Auto Edit preferences and rules, "
               "your revision requests in words, and the list of Cutroom commands. Never your video, sound or "
               "picture files. (Frames of your video go only to a vision model, after a notice of their own.)")
# The vision task's notice, asked once per provider before the first frame leaves the PC.
WHAT_LEAVES_FRAMES = ("What leaves this PC for vision: still frames from your video - at most 8 small JPEG pictures "
                      "in a request, 1024 pixels at most on the long side - and the short request that goes with "
                      "them (what to look for, and the times of the shots). Never your video or sound files "
                      "themselves.")
NOTICES = {"text": WHAT_LEAVES, "frames": WHAT_LEAVES_FRAMES}
SUBSCRIPTION = frozenset({"claude_cli"})  # Leaves the PC, but the owner's subscription pays: no price per request.
# Never the vision task's model (the critic's frames stay on this PC); Claude (CLI) sees only the few frames the
# planner shows it, through its Read tool in its own empty folder (claude_cli.py).
TEXT_ONLY = frozenset({"claude_cli"})


def consent_question(provider_id: str, what: str = "text") -> tuple[str, str]:
    """(title, question) of the one-time notice before ``what`` ("text" or "frames") goes to a paid provider."""
    info = PROVIDERS[provider_id]
    if what == "frames":
        return ("Vision - Before Any Frame Leaves This PC",
                f"{info.title} runs on the provider's servers. {WHAT_LEAVES_FRAMES}\n\nSend frames to it? (Asked "
                "once for this provider; Auto Edit > Model Settings can turn vision off, or choose a model on this "
                "PC, at any time.)")
    if provider_id == "claude_cli":
        return ("Auto Edit - Before Anything Leaves This PC",
                f"{info.title}: Claude Code on this PC sends the request to Anthropic's servers under your Claude "
                f"subscription. {WHAT_LEAVES}\n\nIt costs no money per request, but it uses your subscription's usage "
                "limit. Send it for Auto Edit plans? (Asked once; Auto Edit > Model Settings can switch back to Qwen "
                "at any time.)")
    return ("Auto Edit - Before Anything Leaves This PC",
            f"{info.title} runs on the provider's servers. {WHAT_LEAVES}\n\nSend it for Auto Edit plans? (Asked "
            "once; Auto Edit > Model Settings can switch to an offline model at any time.)")


def ask_consent(settings: "AISettings", provider_id: str, ask, what: str = "text") -> bool:
    """The consent path for a paid provider: True when ``what`` may go to it. Asked once per provider and kind:
    ``ask(title, question) -> bool`` is called only when nothing is recorded yet; a yes is recorded with the
    date, a no records nothing (asked again next time) and nothing is sent."""
    if settings.consented(provider_id, what):
        return True
    if ask is None or not ask(*consent_question(provider_id, what)):
        return False
    settings.record_consent(provider_id, True, what)
    return True


# ----------------------------------------------------------------------------- pictures for vision models
MAX_IMAGES = 8      # Pictures in one request.
IMAGE_SIDE = 1024   # Pixels on the long side, at most.
JPEG_QUALITY = 85
# Names of models that see pictures, for the servers that do not say (Ollama, LM Studio, other compatible servers).
SEEING_NAMES = ("vl", "vision", "llava", "gemma3", "gemma-3", "minicpm-v", "moondream", "pixtral", "llama4",
                "llama-4", "mistral-small3.1", "mistral-small-3.1", "mistral-small3.2", "mistral-small-3.2",
                "multimodal", "molmo", "idefics", "paligemma", "omni", "glm-4v", "glm-4.1v", "glm-4.5v",
                "qwen3.5")  # Qwen 3.5: every size reads text and pictures (ollama.com/library/qwen3.5, 14 Nov 2026).


OTHER_LOCAL_SERVERS = ("ollama", "lmstudio", "openai_compatible")  # Model servers other programs run on this PC.


def server_answers(choice: dict, timeout: float = 1.5) -> bool:
    """Whether another program's model server on this PC (Ollama, LM Studio, another OpenAI-compatible server)
    answers at the choice's address. Any HTTP answer counts (a key it wants is the plan's own error to report); an
    address that is not on this PC is not asked and counts as answering."""
    info = PROVIDERS[choice["provider"]]
    endpoint = str(choice.get("endpoint") or info.endpoint).rstrip("/")
    if not _loopback(endpoint):
        return True
    url = f"{endpoint}/api/tags" if info.id == "ollama" else f"{endpoint}/models"
    try:
        with _DIRECT.open(url, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def prefer_installed_local(own: dict, choice: dict, *, installed: bool, answers=server_answers) -> tuple[dict, str]:
    """A Local video whose plan provider is a paid one plans with the last local provider chosen
    (AISettings.local_choice). When that is another program's server that does not answer - Ollama remembered from
    an earlier choice, not installed or not running (the owner's "Daily Short with Ollama", 13 November) - and
    Cutroom's own local model is installed, Cutroom's own plans instead. (choice, a sentence for the status bar)."""
    if (not PROVIDERS[own["provider"]].leaves_pc or choice["provider"] not in OTHER_LOCAL_SERVERS or not installed
            or answers(choice)):
        return choice, ""
    info = PROVIDERS["local"]
    return ({"provider": "local", "model": "", "endpoint": info.endpoint},
            f"{PROVIDERS[choice['provider']].title} is not running on this PC, so Cutroom's own local model plans "
            "this video.")


def missing_local_server(own: dict, choice: dict, *, installed: bool, answers=None) -> str:
    """The question to ask before a Local video plans with the remembered Ollama / LM Studio / other server on this
    PC (the plan's own provider is a paid one: prefer_installed_local) when that server does not answer and no
    Cutroom local model is installed either - so nothing could plan (the owner's screenshot of 13 November: Ollama
    is not installed on his PC). "" when there is nothing to ask. ``answers``: server_answers unless given."""
    if installed or not PROVIDERS[own["provider"]].leaves_pc or choice["provider"] not in OTHER_LOCAL_SERVERS:
        return ""
    if (answers or server_answers)(choice):
        return ""
    names = {"ollama": "Ollama", "lmstudio": "LM Studio"}
    endpoint = str(choice.get("endpoint") or PROVIDERS[choice["provider"]].endpoint)
    name = names.get(choice["provider"]) or f"The model server at {endpoint}"
    return (f"{name} is not running on this PC and no Cutroom local model is installed. Set up Cutroom's local "
            "model now?")


def model_can_see(model: str) -> bool:
    """Whether a model's name is one of a vision model (Qwen3-VL, Qwen2.5-VL, LLaVA, Gemma 3, MiniCPM-V...)."""
    name = (model or "").lower()
    if any(small in name for small in ("gemma3:1b", "gemma-3-1b", "gemma3:270m", "gemma-3-270m")):
        return False  # Gemma 3's smallest sizes read text only.
    return any(word in name for word in SEEING_NAMES)


def _jpeg(path) -> bytes:
    """One picture as JPEG bytes, at most IMAGE_SIDE pixels on its long side. A JPEG that is small enough is sent
    as it is; anything else is read with Qt, scaled down (smoothly, keeping its shape) and saved as JPEG."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
    from PySide6.QtGui import QImage, QImageReader
    name = Path(str(path)).name
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if (bytes(reader.format()).lower() in (b"jpeg", b"jpg") and size.isValid()
            and max(size.width(), size.height()) <= IMAGE_SIDE):
        try:
            return Path(path).read_bytes()
        except OSError as error:
            raise ProviderError(f"The picture {name} could not be read ({error}); nothing was sent.") from error
    image = reader.read()
    if image.isNull():
        raise ProviderError(f"The picture {name} could not be read ({reader.errorString()}); nothing was sent.")
    if max(image.width(), image.height()) > IMAGE_SIDE:
        image = image.scaled(IMAGE_SIDE, IMAGE_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "JPG", JPEG_QUALITY):
        raise ProviderError(f"The picture {name} could not be made into a JPEG; nothing was sent.")
    buffer.close()
    return bytes(data)


def prepare_images(images) -> list[str]:
    """The pictures of a request (paths of image files) as base64 JPEG text, in their order: at most MAX_IMAGES,
    each at most IMAGE_SIDE pixels on its long side. More pictures than that are refused with a sentence."""
    paths = list(images or [])
    if len(paths) > MAX_IMAGES:
        raise ProviderError(f"A request can carry at most {MAX_IMAGES} pictures ({len(paths)} were given); send "
                            "them in smaller groups. Nothing was sent.")
    return [base64.b64encode(_jpeg(path)).decode("ascii") for path in paths]


def _about_pictures(error: ProviderError) -> bool:
    """A service's refusal that is about the pictures (a model that cannot see them)."""
    text = str(error).lower()
    return any(word in text for word in ("image", "vision", "multimodal", "mmproj", "modalit"))


# ----------------------------------------------------------------------------- HTTP (standard library only)
# Loopback servers (Ollama, LM Studio, Cutroom's own model server) are reached directly: the Windows system proxy
# does not bypass 127.0.0.1 on every PC, and a request to the local model that goes out through the proxy fails.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _loopback(url: str) -> bool:
    return (urllib.parse.urlsplit(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


# A cloud service that is busy (429 too many requests, 5xx overloaded - Google's "This model is currently
# experiencing high demand") is asked again after these waits before the owner sees an error; the Anthropic SDK does
# the same for Claude (max_retries=2). A Retry-After longer than RETRY_AFTER_CAP_S is not waited for. Loopback
# servers are never asked twice (a local model that failed would only fail again, slowly).
CLOUD_RETRY_WAITS_S = (2.0, 6.0)
RETRY_AFTER_CAP_S = 20.0
BUSY_CODES = (429, 500, 502, 503, 504, 529)
_sleep = time.sleep  # Tests replace it.


def _service_name(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    if host.endswith("googleapis.com"):
        return "Google Gemini"
    if host.endswith("openai.com"):
        return "OpenAI"
    if host.endswith("anthropic.com"):
        return "Anthropic"
    return host or "The model service"


def _service_message(detail: str) -> str:
    """The sentence inside a service's JSON error ({"error": {"message": ...}}), else the text itself, short."""
    try:
        value = json.loads(detail)
    except ValueError:
        value = None
    if isinstance(value, dict):
        error = value.get("error")
        message = error.get("message") if isinstance(error, dict) else error if isinstance(error, str) else None
        message = message if isinstance(message, str) else value.get("message")
        if isinstance(message, str) and message.strip():
            return " ".join(message.split())[:240]
    return " ".join(detail.split())[:240]


def _busy_error(url: str, code: int, detail: str, tries: int) -> ProviderError:
    service, said = _service_name(url), _service_message(detail)
    said = f' It said: "{said}"' if said else ""
    tried = "once" if tries == 1 else f"{tries} times"
    if code == 429:
        text = (f"{service} says there are too many requests for this key right now (429): a rate limit, or the "
                f"free tier's daily quota.{said} Cutroom tried {tried}. Wait a minute and try again; if it "
                f"keeps happening, check the key's quota and billing with {service}.")
    else:
        text = (f"{service} is busy right now ({code}): too many people are using this model at the moment.{said} "
                f"This is not a problem with your key or with Cutroom; Cutroom tried {tried}. Try again in a "
                "minute, or choose another model in Auto Edit > Model Settings.")
    error = ProviderError(text, retryable=True)
    error.status = code
    return error


def _retry_after(error: urllib.error.HTTPError) -> float | None:
    try:
        value = float((error.headers or {}).get("retry-after", ""))
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _request(url: str, *, body: dict | None = None, headers: dict | None = None, timeout: float = 300) -> dict:
    """One JSON request; a busy cloud service (BUSY_CODES) is asked again after CLOUD_RETRY_WAITS_S."""
    waits = () if _loopback(url) else CLOUD_RETRY_WAITS_S
    for attempt in range(len(waits) + 1):
        try:
            return _request_once(url, body=body, headers=headers, timeout=timeout)
        except urllib.error.HTTPError as error:
            try:
                detail = error.read().decode("utf-8", "replace")[:2000]
            except OSError:
                detail = ""
            if _loopback(url):
                raise _local_http_error(error.code, detail) from error
            if error.code not in BUSY_CODES:
                raise _http_error(error, detail) from error
            wait = _retry_after(error)
            wait = waits[attempt] if attempt < len(waits) and wait is None else wait
            if attempt >= len(waits) or wait is None or wait > RETRY_AFTER_CAP_S:
                raise _busy_error(url, error.code, detail, attempt + 1) from error
            _sleep(wait)
    raise AssertionError("unreachable")


def _with_status(error: ProviderError, code: int) -> ProviderError:
    """The HTTP status a service answered, on the error (``status``): Auto Edit's failure question says "often over
    in a minute" only for a busy service (429 or 5xx), never for a server that is not there."""
    error.status = int(code)
    return error


def busy_service(error) -> bool:
    """Whether a failure was a busy service - it answered 429 or 5xx - rather than one that could not be reached."""
    status = getattr(error, "status", None)
    return isinstance(status, int) and (status == 429 or status >= 500)


def _http_error(error: urllib.error.HTTPError, detail: str) -> ProviderError:
    retryable = error.code in BUSY_CODES or error.code in (408, 409)
    if error.code in (401, 403):
        return _with_status(ProviderError(f"The key was not accepted ({error.code}). Check it in Auto Edit > Model "
                                          "Settings."), error.code)
    said = _service_message(detail)
    return _with_status(ProviderError(f"The model service answered {error.code}" + (f": {said}" if said else "."),
                                      retryable=retryable), error.code)


def _local_http_error(code: int, detail: str) -> ProviderError:
    """An error answer of a model server on this PC (Cutroom's llama-server, Ollama, LM Studio) in plain words: the
    prompt larger than the model's context, a server still loading or busy, else its own sentence (not its JSON)."""
    if code in (401, 403):  # LM Studio or another server on this PC may have a key of its own.
        return _with_status(ProviderError(f"The key was not accepted ({code}). Check it in Auto Edit > Model "
                                          "Settings."), code)
    said = _service_message(detail)
    lowered = said.lower()
    if "context" in lowered and any(word in lowered for word in ("exceed", "too long", "size", "length")):
        return _with_status(ProviderError(
            "The timeline's text is too long for the model on this PC (it is larger than the model's context). Plan "
            "a shorter part of the timeline (set In and Out), or choose a model with a larger context in Auto Edit > "
            f"Model Settings. (It said: \"{said}\")"), code)
    if code == 503 or "loading model" in lowered or "no slot" in lowered:
        return _with_status(ProviderError("The model on this PC is still loading or busy with another request. Wait "
                                          "a moment and try again." + (f" (It said: \"{said}\")" if said else ""),
                                          retryable=True), code)
    return _with_status(ProviderError(f"The model on this PC answered {code}" + (f": {said}" if said else "."),
                                      retryable=code in BUSY_CODES or code in (408, 409)), code)


# The model servers on this PC by port, for "not running" in plain words (_server_down).
_LOCAL_SERVER_NAMES = {"local": "Cutroom's local model server", "ollama": "Ollama", "lmstudio": "LM Studio"}


def _server_down(url: str) -> str:
    """The sentence for a model server on this PC that refused the connection (it is not running): named by its
    address - Cutroom's own server, Ollama, LM Studio, else "the model server at <address>" - with what to do."""
    parts = urllib.parse.urlsplit(url)
    port = parts.port
    name = next((_LOCAL_SERVER_NAMES[key] for key in _LOCAL_SERVER_NAMES
                 if urllib.parse.urlsplit(PROVIDERS[key].endpoint).port == port), "")
    if name == _LOCAL_SERVER_NAMES["local"]:
        return ("Cutroom's local model server stopped. Try Again starts it again; if it keeps stopping, Auto Edit > "
                "Set Up Local AI.")
    instead = ("choose 'Cutroom local model' in Auto Edit > Model Settings (Set Up Local AI installs one when none is "
               "installed).")
    if name == "Ollama":
        return f"Ollama is not running on this PC. Start Ollama, or {instead}"
    if name == "LM Studio":
        return f"LM Studio is not running on this PC (or its local server is off). Start its server, or {instead}"
    address = f"{parts.scheme}://{parts.netloc}"
    return f"The model server at {address} is not running on this PC. Start it, or {instead}"


def _request_once(url: str, *, body: dict | None = None, headers: dict | None = None, timeout: float = 300) -> dict:
    """One try. An HTTP error answer is raised as urllib's HTTPError for _request to judge."""
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="GET" if body is None else "POST", headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT, **(headers or {})})
    opener = _DIRECT.open if _loopback(url) else urllib.request.urlopen
    try:
        with opener(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError:
        raise  # _request judges it (busy services are asked again).
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        if _loopback(url) and (isinstance(reason, TimeoutError) or isinstance(error, TimeoutError)):
            raise ProviderError(f"The model on this PC did not answer within {timeout / 60:.0f} minutes (it was "
                                "still working: a long request on a slow processor). Try a shorter part of the "
                                "timeline, or a smaller model in Auto Edit > Model Settings.", retryable=True) from error
        if _loopback(url) and (isinstance(reason, ConnectionError) or isinstance(error, ConnectionError)):
            # A server on this PC that is not there (refused, WinError 10061): named, with what to do (13 November).
            raise ProviderError(_server_down(url), retryable=True) from error
        raise ProviderError(f"Could not reach {url.split('?')[0]} ({reason}). Is the service running?",
                            retryable=True) from error
    except ValueError as error:
        raise ProviderError("The model service sent an answer that is not JSON.") from error


STALL_S = 600.0  # A streaming local model that sends nothing at all for this long has stopped working.


def _shut(response) -> None:
    """End a streamed response now: the server sees the connection close (llama-server then drops the task) and
    a thread blocked reading it returns."""
    sock = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def release():
        try:
            response.close()  # Waits for a reading thread to let go of the buffer; no longer blocked after shutdown.
        except OSError:
            pass
    threading.Thread(target=release, name="cutroom-model-stream-close", daemon=True).start()


def _stream_chat(url: str, body: dict, *, headers: dict | None = None, progress=None, cancel_event=None,
                 stall_s: float | None = None) -> tuple[str, dict]:
    """A streamed chat completion from Cutroom's llama.cpp server: (the answer's text, its usage). The server
    reports how much of the request it has read (``return_progress``) and then sends the answer piece by piece, so
    there is no limit on the whole request - only on silence (``stall_s``) - and ``progress(stage, done, total,
    elapsed_ms)`` is told: stage "reading" (tokens of the request read / all), then "writing" (tokens written so
    far, total 0); a fifth argument, ``cached``, is how much of the request the server's cache already held (read
    in no time, so not part of the speed). ``cancel_event`` stops it at once (the connection is closed, and the server drops the task);
    InterruptedError then, which a Job reports as cancelled."""
    stall_s = STALL_S if stall_s is None else stall_s
    data = json.dumps({**body, "stream": True, "return_progress": True}).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT, **(headers or {})})
    lines: queue.Queue = queue.Queue()
    holder: dict = {}

    def read():
        try:
            response = holder["response"] = _DIRECT.open(request, timeout=stall_s)
            if holder.get("closed"):  # Cancelled while connecting.
                _shut(response)
                return
            for raw in response:
                lines.put(("line", raw))
            lines.put(("end", None))
        except Exception as error:  # noqa: BLE001 - handed to the waiting thread
            lines.put(("error", error))

    reader = threading.Thread(target=read, name="cutroom-model-stream", daemon=True)
    reader.start()
    parts: list[str] = []
    usage: dict = {}
    written, read_total = 0, 0
    started = time.monotonic()
    last = started

    def close():
        # The socket is shut down rather than the response closed: a close waits for the reading thread's
        # buffer lock, that is for the server's next report (a minute while a slow laptop reads the request).
        holder["closed"] = True
        response = holder.get("response")
        if response is not None:
            _shut(response)

    while True:
        if cancel_event is not None and cancel_event.is_set():
            close()
            raise InterruptedError("Stopped.")
        try:
            kind, value = lines.get(timeout=0.25)
        except queue.Empty:
            if time.monotonic() - last > stall_s:
                close()
                raise ProviderError(f"The model on this PC sent nothing for {stall_s / 60:.0f} minutes; it may be "
                                    "stuck. Try again, or restart Cutroom.", retryable=True)
            continue
        last = time.monotonic()
        if kind == "end":
            break
        if kind == "error":
            if isinstance(value, urllib.error.HTTPError):
                try:
                    detail = value.read().decode("utf-8", "replace")[:2000]
                except OSError:
                    detail = ""
                if _loopback(url):
                    raise _local_http_error(value.code, detail) from value
                raise _http_error(value, detail) from value
            if isinstance(value, (TimeoutError,)) or isinstance(getattr(value, "reason", None), TimeoutError):
                raise ProviderError(f"The model on this PC sent nothing for {stall_s / 60:.0f} minutes; it may be "
                                    "stuck. Try again, or restart Cutroom.", retryable=True) from value
            reason = getattr(value, "reason", value)
            if _loopback(url) and (isinstance(reason, ConnectionError) or isinstance(value, ConnectionError)):
                raise ProviderError(_server_down(url), retryable=True) from value  # Not running: named (13 Nov).
            raise ProviderError(f"Could not reach {url} ({reason}). Is the service running?",
                                retryable=True) from value
        line = value.decode("utf-8", "replace").strip()
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            break
        try:
            chunk = json.loads(payload)
        except ValueError:
            continue
        if not isinstance(chunk, dict):
            continue
        if chunk.get("error"):
            raise ProviderError(f"The model service failed: {str(chunk['error'])[:300]}", retryable=True)
        report = chunk.get("prompt_progress")
        if isinstance(report, dict):
            read_total = int(report.get("total") or read_total)
        if isinstance(report, dict) and progress is not None:
            progress("reading", int(report.get("processed") or 0), int(report.get("total") or 0),
                     int(report.get("time_ms") or 0), int(report.get("cache") or 0))
        for choice in chunk.get("choices") or []:
            piece = (choice.get("delta") or {}).get("content")
            if piece:
                parts.append(piece)
                written += 1
                if progress is not None:
                    progress("writing", written, 0, int((time.monotonic() - started) * 1000))
        if isinstance(chunk.get("usage"), dict):
            usage = chunk["usage"]
    close()
    if not usage and (read_total or written):  # The server did not say: what it reported instead.
        usage = {"prompt_tokens": read_total, "completion_tokens": written}
    return "".join(parts), usage


def parse_json(text: str) -> dict:
    """The JSON object in a model's answer (a code fence or text around it is tolerated)."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ProviderError("The model did not answer with a JSON object.", retryable=True)
    try:
        value = json.loads(text[start:end + 1])
    except ValueError as error:
        raise ProviderError(f"The model's JSON could not be read ({error}).", retryable=True) from error
    if not isinstance(value, dict):
        raise ProviderError("The model did not answer with a JSON object.", retryable=True)
    return value


# ----------------------------------------------------------------------------- providers
class Provider:
    def __init__(self, info: ProviderInfo, *, endpoint: str = "", model: str = "", key: str = ""):
        self.info = info
        self.endpoint = (endpoint or info.endpoint).rstrip("/")
        self.model = model or info.model
        self.key = key
        # Tokens of the latest answer {"input", "output"} for the agent runtime's token budget (None: not told).
        self.last_usage: dict | None = None

    @property
    def id(self) -> str:
        return self.info.id

    def models(self, timeout: float = 5) -> list[str]:
        raise NotImplementedError

    def complete_json(self, system: str, prompt: str, schema: dict, *, name: str = "plan",
                      timeout: float = 600, images=None) -> dict:
        """The answer to a request as a JSON object following ``schema``. ``images``: paths of up to MAX_IMAGES
        pictures to look at (JPEG, or anything Qt reads), only for a provider and model that can see."""
        raise NotImplementedError

    @property
    def supports_images(self) -> bool:
        """Whether this provider, with its model, can look at pictures (``complete_json(images=...)``)."""
        return False

    def cannot_see(self) -> str:
        """The sentence a provider that cannot see answers a request with pictures."""
        return (f"{self.info.title} with the model '{self.model or '(none)'}' cannot see pictures, so no frame was "
                "sent. Choose a vision model (Qwen3-VL, Gemma 3, LLaVA, or a paid service) for Vision in Auto Edit "
                "> Model Settings.")

    def _pictures(self, images) -> list[str]:
        """The request's pictures as base64 JPEG ([] without any); a provider that cannot see refuses first."""
        if not images:
            return []
        if not self.supports_images:
            raise ProviderError(self.cannot_see())
        return prepare_images(images)

    def _blind(self, error: ProviderError) -> ProviderError:
        """A service's refusal of the pictures (_about_pictures), said as what it is."""
        return ProviderError(f"{self.info.title} could not look at the pictures ({error}). Choose a vision model for "
                             "Vision in Auto Edit > Model Settings.")

    def _require(self) -> None:
        if self.info.needs_key and not self.key:
            raise ProviderError(f"{self.info.title} needs your API key: Auto Edit > Model Settings.")
        if not self.model:
            raise ProviderError(f"Choose a model for {self.info.title} in Auto Edit > Model Settings.")


class NoModelProvider(Provider):
    """The vision task without a model: nothing is asked; every request is refused with a sentence (the face and
    scene detectors do the work)."""

    def models(self, timeout: float = 5) -> list[str]:
        return []

    def cannot_see(self) -> str:
        return ("No vision model is chosen, so no frame was sent. That is optional: without one, Cutroom's face and "
                "scene detectors do this work; Auto Edit > Model Settings chooses one.")

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        raise ProviderError(self.cannot_see())


# ----------------------------------------------------------------------------- Ollama
# The context Cutroom asks Ollama for: a plan's request is 4 000 - 8 500 tokens and its answer up to about 1 000, and
# Ollama's own default (a few thousand tokens) cuts a longer request off without a word. The same as Cutroom's own 4B
# model reads (ai_local.MODELS["qwen3-4b"]["context"]); never more than the model itself can read (/api/show).
OLLAMA_CONTEXT = 12288
OLLAMA_SHOW_TIMEOUT_S = 15.0
# What /api/show said of a model, per (server, model) once it answered: {"vision", "thinking", "context", "num_ctx"}.
_OLLAMA_FACTS: dict[tuple[str, str], dict] = {}
# Models that refused the "think" switch (an older Ollama, or a model without it): asked without it from then on.
_OLLAMA_NO_THINK: set[tuple[str, str]] = set()


def _ollama_key(endpoint: str, model: str) -> tuple[str, str]:
    """(server, model) with Ollama's own default tag: "qwen3.5" is "qwen3.5:latest"."""
    model = (model or "").strip()
    return endpoint.rstrip("/"), model if ":" in model.rsplit("/", 1)[-1] else f"{model}:latest"


def ollama_pull_sentence(model: str) -> str:
    """The plain sentence for a model Ollama does not have yet, with the exact command to get it."""
    return (f"Ollama does not have the model '{model}' yet. Open a Command Prompt and type: ollama pull {model} "
            "- or choose a model you already have in Auto Edit > Model Settings.")


def _not_pulled(error: ProviderError) -> bool:
    """Ollama's answer for a model it does not have: 404 "model 'x' not found"."""
    return getattr(error, "status", None) == 404 and "not found" in str(error).lower()


def _about_thinking(error: ProviderError) -> bool:
    """Ollama's refusal of the "think" switch ("model does not support thinking", an unknown field)."""
    return getattr(error, "status", None) in (400, None) and "think" in str(error).lower()


def ollama_facts(endpoint: str, model: str, *, timeout: float = OLLAMA_SHOW_TIMEOUT_S) -> dict:
    """What Ollama's /api/show says of a model: "vision" and "thinking" (True / False, None when it does not list
    capabilities), "context" (the longest the model reads, 0 if not said) and "num_ctx" (its Modelfile's own setting,
    0 if none). Kept per server and model once Ollama answered; {} when it could not be asked. A model Ollama does
    not have raises the sentence with the `ollama pull` to type."""
    key = _ollama_key(endpoint, model)
    if key in _OLLAMA_FACTS:
        return _OLLAMA_FACTS[key]
    try:
        data = _request(f"{key[0]}/api/show", body={"model": model}, timeout=timeout)
    except ProviderError as error:
        if _not_pulled(error):
            raise _with_status(ProviderError(ollama_pull_sentence(model)), 404) from error
        return {}  # Not asked (an older Ollama, a slow answer): the request itself says what is wrong, if anything.
    if not isinstance(data, dict):
        return {}
    capabilities = data.get("capabilities")
    capabilities = [str(item) for item in capabilities] if isinstance(capabilities, list) else None
    info = data.get("model_info") if isinstance(data.get("model_info"), dict) else {}
    context = max((value for name, value in info.items() if str(name).endswith(".context_length")
                   and isinstance(value, int) and not isinstance(value, bool)), default=0)
    num_ctx = 0
    for line in str(data.get("parameters") or "").splitlines():
        words = line.split()
        if len(words) == 2 and words[0] == "num_ctx" and words[1].isdigit():
            num_ctx = int(words[1])
    facts = {"vision": None if capabilities is None else "vision" in capabilities,
             "thinking": None if capabilities is None else "thinking" in capabilities,
             "context": context, "num_ctx": num_ctx}
    _OLLAMA_FACTS[key] = facts
    return facts


def ollama_on_card(endpoint: str, model: str, *, timeout: float = 1.5, check: dict | None = None) -> bool:
    """Whether Ollama runs ``model`` on the graphics card. When the model is loaded, Ollama's /api/ps says how much
    of it is in the card's memory ("size_vram": at least half counts); when it is not loaded (or /api/ps cannot be
    asked), whether this PC has a graphics card of its own (ai_local.pc_check, or ``check``) - Ollama uses an
    NVIDIA or AMD card by itself. Cutroom's own model on the processor is offered Ollama only when Ollama is on
    the card (the owner's RTX 2060: the same request read 43 times faster there, 14 November 2026)."""
    key = _ollama_key(endpoint, model)
    try:
        with _DIRECT.open(f"{key[0]}/api/ps", timeout=timeout) as response:
            loaded = json.loads(response.read().decode("utf-8")).get("models")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, AttributeError):
        loaded = None
    for item in loaded if isinstance(loaded, list) else ():
        if isinstance(item, dict) and _ollama_key(endpoint, str(item.get("name") or item.get("model") or ""))[1] \
                == key[1]:
            size, vram = float(item.get("size") or 0), float(item.get("size_vram") or 0)
            return bool(size) and vram >= size / 2
    check = _pc_check() if check is None else check
    return bool(check.get("graphics_card"))


def ollama_context(facts: dict) -> int:
    """The context to ask for: OLLAMA_CONTEXT, or the model's own Modelfile setting when larger, never more than
    the model reads."""
    wanted = max(OLLAMA_CONTEXT, int(facts.get("num_ctx") or 0))
    return min(wanted, int(facts["context"])) if facts.get("context") else wanted


# A request longer than the context Ollama is asked for is cut by Ollama itself, from the START (the commands and
# the rules), without a word (architecture audit, 17 Nov 2026). So the request is measured first: a longer one asks
# for a larger context, up to OLLAMA_MAX_CONTEXT (a 4B model with this much context still fits a 6 GB card); a
# request longer than that is refused before anything is sent.
OLLAMA_MAX_CONTEXT = 32768
OLLAMA_ANSWER_TOKENS = 2048   # Room kept for the answer.


def ollama_request_context(facts: dict, system: str, prompt: str, pictures: int = 0) -> tuple[int, int]:
    """(the num_ctx to send, the tokens the request needs - ai_budget.count_tokens, which counts Urdu and Arabic
    high, plus the answer's room). Raises ProviderError when even the largest context Cutroom asks for is too
    small."""
    from ai_budget import IMAGE_TOKENS, count_tokens
    needed = count_tokens(system) + count_tokens(prompt) + IMAGE_TOKENS * pictures + OLLAMA_ANSWER_TOKENS
    context = ollama_context(facts)
    if needed <= context:
        return context, needed
    ceiling = min(OLLAMA_MAX_CONTEXT, int(facts["context"])) if facts.get("context") else OLLAMA_MAX_CONTEXT
    if needed > ceiling:
        raise ProviderError(f"This request is longer than the local model can read at once (about {needed} of "
                            f"{ceiling} tokens), so nothing was sent. A long talk is planned in parts.")
    return min(ceiling, -(-needed // 1024) * 1024), needed


def _stream_ollama(url: str, body: dict, *, progress=None, cancel_event=None,
                   stall_s: float | None = None) -> tuple[str, dict]:
    """Ollama's streamed chat (one JSON object a line): (the answer's text, {"prompt_tokens", "completion_tokens"}).
    No limit on the whole answer, only on silence (``stall_s``): Ollama sends nothing while it reads the request,
    then the answer piece by piece. ``progress(stage, done, total, elapsed_ms)`` hears "reading" (0, 0: working,
    Ollama does not say how far) at the start, then "writing" with the pieces so far (its thinking included, when a
    model thinks anyway). ``cancel_event`` closes the connection at once (Ollama then stops) - InterruptedError."""
    stall_s = STALL_S if stall_s is None else stall_s
    data = json.dumps({**body, "stream": True}).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT})
    lines: queue.Queue = queue.Queue()
    holder: dict = {}

    def read():
        try:
            response = holder["response"] = _DIRECT.open(request, timeout=stall_s)
            if holder.get("closed"):  # Cancelled while connecting.
                _shut(response)
                return
            for raw in response:
                lines.put(("line", raw))
            lines.put(("end", None))
        except Exception as error:  # noqa: BLE001 - handed to the waiting thread
            lines.put(("error", error))

    def close():
        holder["closed"] = True
        response = holder.get("response")
        if response is not None:
            _shut(response)

    threading.Thread(target=read, name="cutroom-ollama-stream", daemon=True).start()
    parts: list[str] = []
    usage: dict = {}
    written, heard = 0, False
    started = time.monotonic()
    last = started
    if progress is not None:
        progress("reading", 0, 0, 0)

    def silent() -> ProviderError:
        if heard:
            return ProviderError(f"The model on this PC sent nothing for {stall_s / 60:.0f} minutes; it may be stuck. "
                                 "Try again, or restart Ollama.", retryable=True)
        return ProviderError(f"The model on this PC did not answer within {stall_s / 60:.0f} minutes (it was still "
                             "working: a long request on a slow processor). Try a shorter part of the timeline, or a "
                             "smaller model in Auto Edit > Model Settings.", retryable=True)

    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Stopped.")
            try:
                kind, value = lines.get(timeout=0.25)
            except queue.Empty:
                if time.monotonic() - last > stall_s:
                    raise silent() from None
                continue
            last = time.monotonic()
            if kind == "end":
                break
            if kind == "error":
                if isinstance(value, urllib.error.HTTPError):
                    try:
                        detail = value.read().decode("utf-8", "replace")[:2000]
                    except OSError:
                        detail = ""
                    raise _local_http_error(value.code, detail) from value
                reason = getattr(value, "reason", value)
                if isinstance(value, TimeoutError) or isinstance(reason, TimeoutError):
                    raise silent() from value
                if isinstance(reason, ConnectionError) or isinstance(value, ConnectionError):
                    raise ProviderError(_server_down(url), retryable=True) from value
                raise ProviderError(f"Could not reach {url} ({reason}). Is Ollama running?",
                                    retryable=True) from value
            heard = True
            try:
                chunk = json.loads(value.decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                raise ProviderError(f"Ollama stopped: {str(chunk['error'])[:300]}", retryable=True)
            message = chunk.get("message") if isinstance(chunk.get("message"), dict) else {}
            piece, thought = message.get("content"), message.get("thinking")
            if piece:
                parts.append(str(piece))
            if piece or thought:
                written += 1
                if progress is not None:
                    progress("writing", written, 0, int((time.monotonic() - started) * 1000))
            if chunk.get("done"):
                usage = {"prompt_tokens": int(chunk.get("prompt_eval_count") or 0),
                         "completion_tokens": int(chunk.get("eval_count") or 0)}
                break
    finally:
        close()
    return "".join(parts), usage


class OllamaProvider(Provider):
    """An Ollama install on this PC (or another address): its streamed chat API with the JSON schema as "format",
    the context Cutroom's requests need (num_ctx), thinking off for a quick JSON answer, and what /api/show says of
    the model (pictures, its longest context)."""

    def models(self, timeout: float = 5) -> list[str]:
        data = _request(f"{self.endpoint}/api/tags", timeout=timeout)
        return sorted(model["name"] for model in data.get("models", []))

    @property
    def reports_progress(self) -> bool:
        """Streamed: the planner shows the pieces written so far and Cancel stops at once."""
        return True

    @property
    def supports_images(self) -> bool:
        """What Ollama said of the model (/api/show "vision", once Cutroom asked it), else the model's name."""
        known = _OLLAMA_FACTS.get(_ollama_key(self.endpoint, self.model), {}).get("vision")
        return model_can_see(self.model) if known is None else known

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, progress=None, cancel_event=None,
                      images=None):
        self._require()
        pictures = self._pictures(images)  # Refused here, before anything is sent, when the model cannot see.
        facts = ollama_facts(self.endpoint, self.model)
        if pictures and facts.get("vision") is False:
            raise ProviderError(self.cannot_see())  # Ollama itself says this model reads text only.
        user = {"role": "user", "content": prompt}
        if pictures:
            user["images"] = pictures  # Ollama's chat API: base64 pictures on the message.
        num_ctx, _needed = ollama_request_context(facts, system, prompt, len(pictures or ()))
        body = {"model": self.model, "format": schema,
                "options": {"temperature": 0, "num_ctx": num_ctx},
                "messages": [{"role": "system", "content": system}, user]}
        key = _ollama_key(self.endpoint, self.model)
        if facts.get("thinking") is not False and key not in _OLLAMA_NO_THINK:
            body["think"] = False  # A JSON answer needs no thinking first (Qwen3 / 3.5 think by default: slow on 4B).
        try:
            try:
                text, usage = _stream_ollama(f"{self.endpoint}/api/chat", body, progress=progress,
                                             cancel_event=cancel_event)
            except ProviderError as error:
                if "think" not in body or not _about_thinking(error):
                    raise
                _OLLAMA_NO_THINK.add(key)  # This model (or this Ollama) does not know the switch: once without it.
                body.pop("think")
                text, usage = _stream_ollama(f"{self.endpoint}/api/chat", body, progress=progress,
                                             cancel_event=cancel_event)
        except ProviderError as error:
            if _not_pulled(error):
                raise _with_status(ProviderError(ollama_pull_sentence(self.model)), 404) from error
            if pictures and _about_pictures(error):
                raise self._blind(error) from error
            raise
        self.last_usage = ({"input": int(usage.get("prompt_tokens") or 0),
                            "output": int(usage.get("completion_tokens") or 0)} if usage else None)
        return parse_json(text)


class OpenAICompatibleProvider(Provider):
    """LM Studio, Cutroom's own llama.cpp server, OpenAI itself and any compatible endpoint."""

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def models(self, timeout: float = 5) -> list[str]:
        data = _request(f"{self.endpoint}/models", headers=self._headers(), timeout=timeout)
        return sorted(model["id"] for model in data.get("data", []) if model.get("id"))

    @property
    def reports_progress(self) -> bool:
        """Cutroom's own llama.cpp server streams its reading progress (``complete_json(progress=, cancel_event=)``)."""
        return self.info.id == "local"

    @property
    def supports_images(self) -> bool:
        """OpenAI's models see; Cutroom's own server sees when its install has an image encoder (a Qwen3-VL
        install); another server's model sees when its name is one of a vision model."""
        if self.info.id == "openai":
            return True
        if self.info.id == "local":
            import ai_local
            record = ai_local.installed()
            return bool(record and record.get("vision"))
        return model_can_see(self.model)

    def cannot_see(self) -> str:
        if self.info.id != "local":
            return super().cannot_see()
        import ai_local
        record = ai_local.installed()
        if record is None:
            return ("No local model is installed, so nothing on this PC can look at frames and none was sent. Auto "
                    "Edit > Set Up Local AI installs Qwen3-VL (it needs 12 GB of memory and a graphics card), or "
                    "choose another vision model in Auto Edit > Model Settings.")
        title = ai_local.MODELS.get(record.get("model_key"), {}).get("title", "the local model")
        return (f"The local model installed ({title}) cannot see pictures, so no frame was sent. Auto Edit > Set Up "
                "Local AI installs Qwen3-VL, or choose another vision model in Auto Edit > Model Settings.")

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, progress=None, cancel_event=None,
                      images=None):
        self._require()
        pictures = self._pictures(images)
        content = prompt
        if pictures:  # The pictures first, then the words (OpenAI's image_url parts with data URIs).
            content = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{picture}"}}
                       for picture in pictures] + [{"type": "text", "text": prompt}]
        body = {"model": self.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": name, "strict": True, "schema": schema}}}
        if not self.info.leaves_pc:
            body["temperature"] = 0  # Local models: the same plan for the same input.
        if self.info.id == "openai":
            body["max_completion_tokens"] = PAID_OUTPUT_CAP  # The budget's longest answer (ai_budget).
        if self.reports_progress:
            # Streamed: no limit on the whole answer (a long request on a slow laptop takes many minutes), only on
            # silence; the reading progress goes to the panel, and Cancel closes the connection at once.
            try:
                text, usage = _stream_chat(f"{self.endpoint}/chat/completions", body, headers=self._headers(),
                                           progress=progress, cancel_event=cancel_event)
            except ProviderError as error:
                if pictures and _about_pictures(error):
                    raise self._blind(error) from error
                raise
            self.last_usage = {"input": int(usage.get("prompt_tokens") or 0),
                               "output": int(usage.get("completion_tokens") or 0)} if usage else None
            return parse_json(text)
        try:
            data = _request(f"{self.endpoint}/chat/completions", body=body, headers=self._headers(),
                            timeout=timeout)
        except ProviderError as error:
            if pictures and _about_pictures(error):
                raise self._blind(error) from error
            raise
        usage = (data.get("usage") or {}) if isinstance(data, dict) else {}
        details = usage.get("prompt_tokens_details") if isinstance(usage.get("prompt_tokens_details"), dict) else {}
        self.last_usage = {"input": int(usage.get("prompt_tokens") or 0),
                           "output": int(usage.get("completion_tokens") or 0),
                           "cache_read": int(details.get("cached_tokens") or 0)}
        try:
            return parse_json(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as error:
            raise ProviderError("The model service's answer had no message.") from error


class GeminiProvider(Provider):
    BASE = "https://generativelanguage.googleapis.com/v1beta"

    def models(self, timeout: float = 5) -> list[str]:
        self._require_key()
        data = _request(f"{self.BASE}/models", headers={"x-goog-api-key": self.key}, timeout=timeout)
        return sorted(model["name"].split("/", 1)[-1] for model in data.get("models", [])
                      if "generateContent" in model.get("supportedGenerationMethods", []))

    def _require_key(self) -> None:
        if not self.key:
            raise ProviderError("Gemini needs your API key: Auto Edit > Model Settings.")

    @property
    def supports_images(self) -> bool:
        return True

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        self._require()
        pictures = self._pictures(images)
        parts = [{"inline_data": {"mime_type": "image/jpeg", "data": picture}} for picture in pictures]
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": parts + [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": schema,
                                     "maxOutputTokens": PAID_OUTPUT_CAP}}
        data = _request(f"{self.BASE}/models/{self.model}:generateContent", body=body,
                        headers={"x-goog-api-key": self.key}, timeout=timeout)
        usage = (data.get("usageMetadata") or {}) if isinstance(data, dict) else {}
        self.last_usage = {"input": int(usage.get("promptTokenCount") or 0),
                           "output": int(usage.get("candidatesTokenCount") or 0)
                           + int(usage.get("thoughtsTokenCount") or 0),
                           "cache_read": int(usage.get("cachedContentTokenCount") or 0)}
        try:
            candidate = data["candidates"][0]
            text = "".join(part.get("text", "") for part in candidate["content"]["parts"])
        except (KeyError, IndexError, TypeError) as error:
            reason = (data.get("promptFeedback") or {}).get("blockReason") if isinstance(data, dict) else None
            raise ProviderError(f"Gemini sent no answer{f' ({reason})' if reason else ''}.") from error
        return parse_json(text)

    def speak(self, text: str, voice: str, *, timeout: float = 300) -> tuple[bytes, int]:
        """Text to speech with a Gemini voice model (voice_generate.py): generateContent asking for AUDIO with one
        of Google's prebuilt voices. Returns (16-bit mono PCM, sample rate); Gemini sends raw PCM ("audio/L16;
        codec=pcm;rate=24000"), which the caller wraps in a WAV. Tokens go to last_usage like a plan's."""
        self._require()
        body = {"contents": [{"role": "user", "parts": [{"text": text}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
        data = _request(f"{self.BASE}/models/{self.model}:generateContent", body=body,
                        headers={"x-goog-api-key": self.key}, timeout=timeout)
        usage = (data.get("usageMetadata") or {}) if isinstance(data, dict) else {}
        self.last_usage = {"input": int(usage.get("promptTokenCount") or 0),
                           "output": int(usage.get("candidatesTokenCount") or 0)}
        try:
            parts = data["candidates"][0]["content"]["parts"]
            sound = next(part.get("inlineData") or part.get("inline_data") for part in parts
                         if part.get("inlineData") or part.get("inline_data"))
            pcm = base64.b64decode(sound["data"])
        except (KeyError, IndexError, TypeError, StopIteration, ValueError) as error:
            reason = (data.get("promptFeedback") or {}).get("blockReason") if isinstance(data, dict) else None
            raise ProviderError(f"Gemini sent no voice{f' ({reason})' if reason else ''}.") from error
        mime = str(sound.get("mimeType") or sound.get("mime_type") or "")
        rate = next((int(part[5:]) for part in mime.replace(" ", "").split(";")
                     if part.startswith("rate=") and part[5:].isdigit()), 24000)
        return pcm, rate


class ClaudeProvider(Provider):
    """Claude through the official anthropic SDK: structured outputs (output_config.format) keep the answer to the
    schema; a declined request is re-run on a fallback model chosen by the API (server-side fallbacks)."""

    def _client(self, timeout: float):
        try:
            import anthropic
        except ImportError as error:
            raise ProviderError("The Claude connector is missing (the anthropic package). Reinstall Cutroom.") from error
        if not self.key:
            raise ProviderError("Claude needs your API key: Auto Edit > Model Settings.")
        return anthropic, anthropic.Anthropic(api_key=self.key, timeout=timeout, max_retries=2)

    def models(self, timeout: float = 5) -> list[str]:
        anthropic, client = self._client(timeout)
        try:
            return sorted(model.id for model in client.models.list())
        except anthropic.APIError as error:
            raise _claude_error(anthropic, error) from error

    @property
    def supports_images(self) -> bool:
        return True

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        self._require()
        pictures = self._pictures(images)
        content = prompt
        if pictures:  # Image content blocks first, then the words.
            content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": picture}}
                       for picture in pictures] + [{"type": "text", "text": prompt}]
        anthropic, client = self._client(timeout)
        params = {"model": self.model, "max_tokens": PAID_OUTPUT_CAP, "system": system,
                  "messages": [{"role": "user", "content": content}],
                  "output_config": {"effort": "high", "format": {"type": "json_schema", "schema": schema}}}
        started = time.monotonic()
        try:
            try:
                response = client.beta.messages.create(**params, betas=["server-side-fallback-2026-07-01"],
                                                       fallbacks="default")
            except anthropic.BadRequestError as error:
                if "fallback" not in str(error).lower():
                    raise
                response = client.messages.create(**params)  # This model or account has no fallbacks.
        except anthropic.APIError as error:
            raise _claude_error(anthropic, error) from error
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.last_usage = {"input": int(getattr(usage, "input_tokens", 0) or 0)
                               + int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
                               + int(getattr(usage, "cache_read_input_tokens", 0) or 0),
                               "output": int(getattr(usage, "output_tokens", 0) or 0),
                               "cache_read": int(getattr(usage, "cache_read_input_tokens", 0) or 0),
                               "cache_write": int(getattr(usage, "cache_creation_input_tokens", 0) or 0)}
            served = getattr(response, "model", None)
            if isinstance(served, str) and served:
                self.last_usage["model"] = served  # A server-side fallback is billed at its own model's price.
            record_request(self.id, self.last_usage.get("model") or self.model, self.last_usage,
                           time.monotonic() - started)
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ProviderError(f"Claude declined this request{f' ({category})' if category else ''}. Try a "
                                "local model for this video.")
        if response.stop_reason == "max_tokens":
            raise ProviderError("Claude's plan was too long and was cut off. Choose a shorter part of the video.",
                                retryable=True)
        text = next((block.text for block in response.content if getattr(block, "type", "") == "text"), "")
        return parse_json(text)


def _claude_error(anthropic, error) -> ProviderError:
    """Readable messages for the SDK's errors, most specific first."""
    if isinstance(error, anthropic.AuthenticationError):
        return ProviderError("Anthropic did not accept the API key. Check it in Auto Edit > Model Settings.")
    if isinstance(error, anthropic.PermissionDeniedError):
        return ProviderError("This Anthropic API key may not use that model or feature.")
    if isinstance(error, anthropic.NotFoundError):
        return ProviderError("Anthropic does not know this model name. Choose one in Auto Edit > Model Settings.")
    if isinstance(error, anthropic.RateLimitError):
        wait = ""
        try:
            wait = f" Try again in {int(error.response.headers.get('retry-after', '60'))} s."
        except (AttributeError, TypeError, ValueError):
            pass
        return _with_status(ProviderError("Anthropic's rate limit for this key was reached." + wait,
                                          retryable=True), 429)
    if isinstance(error, getattr(anthropic, "OverloadedError", ())):
        return _with_status(ProviderError("Anthropic's service is busy (overloaded). Try again in a minute.",
                                          retryable=True), 529)
    if isinstance(error, anthropic.BadRequestError):
        message = str(getattr(error, "message", error))
        if "credit balance" in message.lower():
            return ProviderError("This Anthropic account has no API credits left. Add credits at "
                                 "console.anthropic.com (a Claude.ai subscription does not include API use).")
        return ProviderError(f"Anthropic refused the request: {message}")
    if isinstance(error, anthropic.APIStatusError):
        code = getattr(error, "status_code", 0)
        return _with_status(ProviderError(f"Anthropic's service answered {code}. Try again later.",
                                          retryable=code >= 500), code)
    if isinstance(error, anthropic.APIConnectionError):
        return ProviderError("Could not reach Anthropic. Check the internet connection.", retryable=True)
    return ProviderError(f"The Claude request failed: {error}")


_CLASSES = {"local": OpenAICompatibleProvider, "ollama": OllamaProvider, "lmstudio": OpenAICompatibleProvider,
            "openai_compatible": OpenAICompatibleProvider, "claude": ClaudeProvider, "gemini": GeminiProvider,
            "openai": OpenAICompatibleProvider, NO_MODEL: NoModelProvider}


def make(provider_id: str, *, endpoint: str = "", model: str = "", key: str = "") -> Provider:
    if provider_id not in PROVIDERS:
        raise ProviderError(f"Unknown model provider '{provider_id}'.")
    if provider_id == "claude_cli":
        from claude_cli import ClaudeCliProvider  # Imported when used: claude_cli imports this module.
        return ClaudeCliProvider(PROVIDERS[provider_id], endpoint=endpoint, model=model, key=key)
    return _CLASSES[provider_id](PROVIDERS[provider_id], endpoint=endpoint, model=model, key=key)


# ----------------------------------------------------------------------------- keys (secret_store)
def _dpapi(data: bytes, protect: bool) -> bytes:
    """DPAPI for this Windows account (secret_store.dpapi); a failure is a ProviderError (extensions._Secrets uses
    it for the extensions' own secrets)."""
    import secret_store
    try:
        return secret_store.dpapi(data, protect)
    except secret_store.SecretStoreError as error:
        raise ProviderError(str(error)) from None


_HARDWARE: dict = {}  # ai_local.pc_check() of this PC, read once per run (the graphics query takes a moment).
_HARDWARE_LOCK = threading.Lock()


def _pc_check() -> dict:
    with _HARDWARE_LOCK:
        if not _HARDWARE:
            import ai_local
            try:
                _HARDWARE.update(ai_local.pc_check())
            except (OSError, RuntimeError, ValueError):
                _HARDWARE.update({"memory_gb": 0.0, "adapters": [], "graphics_card": False})
        return dict(_HARDWARE)


class AISettings:
    """<data>/ai: which provider and model each task uses, endpoints, encrypted keys and paid-provider consent.
    Tasks: "plan" (Auto Edit's plans) and "vision" (a model that looks at frames; optional, default by hardware);
    "role:<name>" for a member of the Auto Edit team (agent_runtime.ROLES: a stronger provider for a heavier role;
    unless chosen, the plan's); an extension's own task key is kept the same way. A video's Local / Paid / Mixed
    mode (ai_budget) routes each task to a side: routed_choice, local_choice, paid_choice; "Use this every time" is
    mode_default."""
    TASKS = ("plan", "vision")

    def __init__(self, data_dir, secrets=None):
        import secret_store
        self.folder = Path(data_dir) / "ai"
        # Where the keys live (secret_store.Secrets: Credential Manager for the owner's own data folder).
        self.secrets = secrets if secrets is not None else secret_store.Secrets(data_dir)

    def _read(self, name: str) -> dict:
        try:
            value = json.loads((self.folder / name).read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, name: str, value: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.folder / f"{name}.tmp"
        temporary.write_text(json.dumps(value, indent=1), encoding="utf-8")
        os.replace(temporary, self.folder / name)

    # Choice per task
    def choice(self, task: str = "plan") -> dict:
        """{"provider", "model", "endpoint"} for a task; offline (Cutroom's local model) unless chosen. The vision
        task unless chosen: vision_default() (by hardware, or the paid model that plans); a team role's
        ("role:<name>") and the Shorts ranking's ("rank") unless chosen: the plan's."""
        stored = self._read("settings.json").get("tasks", {}).get(task, {})
        stored = stored if isinstance(stored, dict) else {}
        provider = stored.get("provider")
        if (task.startswith(ROLE_TASK) or task == RANK_TASK) and (provider not in PROVIDERS or provider == NO_MODEL):
            return self.choice("plan")
        if provider not in PROVIDERS or (provider == NO_MODEL and task != "vision"):
            if task == "vision":
                default = self.vision_default()
                return self._seeing(task, {key: default[key] for key in ("provider", "model", "endpoint")})
            provider = "local"
        info = PROVIDERS[provider]
        return self._seeing(task, {"provider": provider, "model": str(stored.get("model") or info.model),
                                   "endpoint": str(stored.get("endpoint") or info.endpoint)})

    def _seeing(self, task: str, choice: dict) -> dict:
        """The vision task's choice, or - when it is Cutroom's own vision model and that model is not installed in
        this data folder - the Ollama model that plans when that one sees pictures (architecture audit, 17 Nov 2026:
        vision pointed at Qwen3-VL 4B, not installed, while qwen3.5:4b planned and sees; every look was refused)."""
        if task != "vision" or choice.get("provider") != "local":
            return choice
        import ai_local
        record = ai_local.installed(self.folder)
        if record and record.get("model_key") == choice.get("model") and record.get("vision"):
            return choice
        return self._ollama_seeing() or choice

    def _ollama_seeing(self) -> dict | None:
        """The Ollama model on this PC that sees pictures, standing in for Cutroom's own models when those are not
        installed: the one that plans, else the last one chosen for plans on this PC (the Local side). None when
        Cutroom's own model is installed or no such Ollama model was chosen (the models audit, 17 Nov 2026: on the
        new laptop Claude (CLI) planned and every look went to the removed local model)."""
        seeing = next(({key: found[key] for key in ("provider", "model", "endpoint")}
                       for found in (self.choice("plan"), self._side("local"))
                       if found and found["provider"] == "ollama" and model_can_see(found["model"])), None)
        if seeing is None:
            return None  # Nothing to stand in: Cutroom's own record is not even read.
        import ai_local
        return None if ai_local.installed(self.folder) else seeing

    def vision_default(self, check: dict | None = None) -> dict:
        """The vision task's choice when the owner made none, with "why" in words: the paid model that plans when
        the owner chose one (it sees pictures; frames still wait for their own notice); otherwise by this PC
        (``check``: ai_local.pc_check(), read once per run when not given) - no vision model under 12 GB of
        memory or without a graphics card (the detectors do the work), Qwen3-VL 2B at 12 to 16 GB, Qwen3-VL 4B
        above."""
        plan = self.choice("plan")
        info = PROVIDERS[plan["provider"]]
        if info.leaves_pc and plan["provider"] not in TEXT_ONLY:
            return {**plan, "why": f"{info.title} plans your edits and sees pictures too; frames go to it only after "
                                   "you agree, once."}
        return self.hardware_vision(check)

    def hardware_vision(self, check: dict | None = None) -> dict:
        """The vision choice for this PC alone, with "why" (vision_default without a paid model; a video in Local
        mode uses it in place of a paid vision choice)."""
        import ai_local
        ollama = self._ollama_seeing()
        if ollama is not None:
            return {**ollama, "why": f"{ollama['model']} on Ollama sees pictures and runs on this PC."}
        check = _pc_check() if check is None else check
        memory = float(check.get("memory_gb") or 0)
        card = check.get("graphics_card")
        card = ai_local.has_graphics_card(check.get("adapters") or []) if card is None else bool(card)
        key = ai_local.recommend_vision(memory, card)
        if key is None:
            need = []
            if memory < ai_local.VISION_MIN_GB:
                need.append(f"{ai_local.VISION_MIN_GB} GB of memory (it has {memory:.1f} GB)")
            if not card:
                need.append("a graphics card")
            return {"provider": NO_MODEL, "model": "", "endpoint": "",
                    "why": "No vision model by default: a local one needs " + " and ".join(need) + ". Cutroom's "
                           "face and scene detectors do the work."}
        return {"provider": "local", "model": key, "endpoint": PROVIDERS["local"].endpoint,
                "why": f"{ai_local.MODELS[key]['title']} suits this PC ({memory:.0f} GB of memory and a graphics "
                       "card); Auto Edit > Set Up Local AI installs it."}

    def choose(self, task: str, provider: str, model: str = "", endpoint: str = "") -> None:
        if provider not in PROVIDERS:
            raise ProviderError(f"Unknown model provider '{provider}'.")
        if provider == NO_MODEL and task != "vision":
            raise ProviderError(f"'{PROVIDERS[NO_MODEL].title}' is only for the vision task; '{task}' needs a model.")
        settings = self._read("settings.json")
        chosen = {"provider": provider, "model": model.strip(), "endpoint": endpoint.strip()}
        settings.setdefault("tasks", {})[task] = chosen
        if task == "plan" and provider != NO_MODEL:
            # The last choice of each side, for a video's mode (ai_budget): Local uses the local one, Paid and
            # Mixed the paid one, whichever of the two plans now.
            sides = settings.get("sides") if isinstance(settings.get("sides"), dict) else {}
            sides["paid" if PROVIDERS[provider].leaves_pc else "local"] = chosen
            settings["sides"] = sides
        self._write("settings.json", settings)

    def chosen(self, task: str) -> bool:
        """Whether the owner chose a provider for the task (otherwise choice() gives its default)."""
        stored = self._read("settings.json").get("tasks", {}).get(task)
        return isinstance(stored, dict) and stored.get("provider") in PROVIDERS

    def reset(self, task: str) -> None:
        """Forget the owner's choice for a task: it follows its default again."""
        settings = self._read("settings.json")
        if isinstance(settings.get("tasks"), dict) and settings["tasks"].pop(task, None) is not None:
            self._write("settings.json", settings)

    # Local / Paid / Mixed (ai_budget; owner's decisions X7, R18)
    def _side(self, side: str) -> dict | None:
        stored = self._read("settings.json").get("sides", {})
        stored = stored.get(side) if isinstance(stored, dict) else None
        if not isinstance(stored, dict) or stored.get("provider") not in PROVIDERS:
            return None
        if PROVIDERS[stored["provider"]].leaves_pc != (side == "paid") or stored["provider"] == NO_MODEL:
            return None
        info = PROVIDERS[stored["provider"]]
        return {"provider": info.id, "model": str(stored.get("model") or info.model),
                "endpoint": str(stored.get("endpoint") or info.endpoint)}

    def local_choice(self) -> dict:
        """The model on this PC a Local (or Mixed) video uses: the plan's when it runs here, else the last local
        one chosen for plans, else Cutroom's own local model."""
        plan = self.choice("plan")
        if not PROVIDERS[plan["provider"]].leaves_pc:
            return plan
        info = PROVIDERS["local"]
        return self._side("local") or self._ollama_seeing() or {"provider": "local", "model": info.model,
                                                                  "endpoint": info.endpoint}

    def paid_choice(self) -> dict | None:
        """The paid provider a Paid or Mixed video uses, or None when none is connected: the plan's when it is a
        paid one, else the last paid one chosen for plans if its key is stored, else the first paid provider with
        a stored key (Claude, Gemini, OpenAI) and its default model."""
        plan = self.choice("plan")
        if PROVIDERS[plan["provider"]].leaves_pc:
            return plan
        last = self._side("paid")
        if last is not None and (not PROVIDERS[last["provider"]].needs_key or self.key(last["provider"])):
            return last
        for info in PROVIDERS.values():
            if info.leaves_pc and self.key(info.id):
                return {"provider": info.id, "model": info.model, "endpoint": info.endpoint}
        return None

    def routed_choice(self, task: str, mode: str) -> dict | None:
        """The choice ``task`` uses for a video in ``mode`` (ai_budget.routed_side): the task's own choice when it
        is already on the right side (a paid task keeps the owner's paid provider and model; vision turned off
        stays off), otherwise the side's choice - local_choice (for vision: the choice for this PC) or
        paid_choice. None: the task should be paid but no paid provider is connected."""
        from ai_budget import routed_side
        own = self.choice(task)
        info = PROVIDERS[own["provider"]]
        side = routed_side(task, mode)
        if own["provider"] == NO_MODEL and (side == "local" or self.chosen(task)):
            return own  # Vision turned off (by the owner, or no model suits this PC): nothing is asked of anyone.
        if side == "local":
            if not info.leaves_pc:
                return own
            if task == "vision":
                local = self.hardware_vision()
                return {key: local[key] for key in ("provider", "model", "endpoint")}
            return self.local_choice()
        if info.leaves_pc:
            return own
        paid = self.paid_choice()
        if task == "vision" and paid is not None and paid["provider"] in TEXT_ONLY:
            return own  # Claude (CLI) reads text only: frames stay with the vision model on this PC.
        return paid

    def mode_default(self) -> dict | None:
        """{"mode", "budget_usd"} when the owner ticked "Use this every time" (every new video uses it without
        being asked); None: asked at each video's start."""
        from ai_budget import MODES, _budget
        stored = self._read("settings.json").get("mode_default")
        if not isinstance(stored, dict) or stored.get("mode") not in MODES:
            return None
        return {"mode": stored["mode"], "budget_usd": _budget(stored.get("budget_usd"))}

    def set_mode_default(self, mode: str | None, budget_usd: float | None = None) -> None:
        """Keep ``mode`` and its budget for every new video ("Use this every time"); None asks at each video."""
        from ai_budget import DEFAULT_BUDGET_USD, MODES, _budget
        settings = self._read("settings.json")
        if mode is None:
            if settings.pop("mode_default", None) is None:
                return
        else:
            if mode not in MODES:
                raise ProviderError(f"Unknown AI mode '{mode}'.")
            settings["mode_default"] = {"mode": mode, "budget_usd": _budget(budget_usd, DEFAULT_BUDGET_USD)}
        self._write("settings.json", settings)

    # Keys
    def key(self, provider: str) -> str:
        """The provider's stored key, "" when none (or it cannot be read on this Windows account)."""
        import secret_store
        try:
            return self.secrets.get(provider)
        except secret_store.SecretStoreError:
            return ""

    def set_key(self, provider: str, key: str) -> None:
        """Keep the key ("" removes it); ProviderError when no place on this PC can keep it."""
        import secret_store
        try:
            self.secrets.set(provider, (key or "").strip())
        except secret_store.SecretStoreError as error:
            raise ProviderError(str(error)) from None

    def key_place(self, provider: str = "") -> str:
        """Where the keys are kept, in plain words (Settings > Connections shows it)."""
        return self.secrets.where(provider)

    # Consent (paid providers: asked once, recorded with the date; "text" for plans, "frames" for vision apart)
    def consented(self, provider: str, what: str = "text") -> bool:
        if not PROVIDERS[provider].leaves_pc:
            return True
        consent = self._read("consent.json")
        if what == "frames":
            frames = consent.get("frames")
            return isinstance(frames, dict) and bool(frames.get(provider))
        return bool(consent.get(provider))

    def record_consent(self, provider: str, given: bool = True, what: str = "text") -> None:
        consent = self._read("consent.json")
        if what == "frames":
            frames = consent.get("frames") if isinstance(consent.get("frames"), dict) else {}
            consent["frames"] = frames
        else:
            frames = consent
        if given:
            frames[provider] = time.strftime("%Y-%m-%d %H:%M:%S")
        else:
            frames.pop(provider, None)
        self._write("consent.json", consent)

    def provider(self, task: str = "plan", choice: dict | None = None) -> Provider:
        """The task's provider; ``choice`` ({"provider", "model", "endpoint"}) in place of the task's own (a video's
        mode routes a task to the other side: routed_choice)."""
        choice = choice or self.choice(task)
        return make(choice["provider"], endpoint=choice["endpoint"], model=choice["model"],
                    key=self.key(choice["provider"]))


# ----------------------------------------------------------------------------- Test API Key (owner's X10 and Q9)
# Model Settings > Test API Key, only when the owner presses it: the provider's model list (free), then ONE tiny
# request to the chosen model (a short question, an answer of at most KEY_TEST_TOKENS tokens: less than a tenth of
# a US cent on the dearest model) - the list alone works for a key without credit, so only a request shows "no
# credit". No retries. The key is never shown (at most "ending in ...wxyz") and never in a message, a log line or an
# exception's text: check_key never raises, and every sentence passes through hide_key.
KEY_TEST_TIMEOUT_S = 20.0
KEY_TEST_TOKENS = 16
KEY_TEST_PROMPT = "Reply with the single word OK."
KEY_PAGES = {"claude": "console.anthropic.com", "openai": "platform.openai.com",
             "gemini": "Google AI Studio (aistudio.google.com)"}
SERVICES = {"claude": "Anthropic", "openai": "OpenAI", "gemini": "Google"}
# A chat subscription is not API access (owner's Q9): said plainly whenever it may be the cause.
SUBSCRIPTION_NOTE = {
    "claude": ("A Claude.ai subscription (Pro or Max) does not include API use: an API key and its credits come from "
               "console.anthropic.com."),
    "openai": ("ChatGPT Plus does not include API use: an API key and its billing come from platform.openai.com."),
    "gemini": ("A Gemini app subscription does not include API use: an API key comes from Google AI Studio "
               "(aistudio.google.com)."),
}
_KEY_PIECE = 8  # Any piece of the key this long or longer is hidden from a sentence.


@dataclass(frozen=True)
class KeyCheck:
    """Test API Key's answer. ``kind``: "works", "wrong_key", "no_credit", "no_api_access", "rate_limit", "busy",
    "no_network", "unknown_model", "refused", "not_sent" or "failed"; ``message``: the whole sentence for the owner
    (the provider named; never the key); ``models``: the models the provider listed."""
    provider: str
    ok: bool
    kind: str
    message: str
    models: tuple = ()
    retryable: bool = False


def key_ending(key: str) -> str:
    """ "the key ending in ...wxyz" for a key long enough that four characters give nothing away; "" otherwise."""
    key = (key or "").strip()
    return f"the key ending in ...{key[-4:]}" if len(key) >= 20 else "the key"


def hide_key(text: str, key: str) -> str:
    """``text`` with the key, and every run of letters, digits, "-" and "_" that holds a piece of it at least
    _KEY_PIECE characters long, replaced by "[key]" (a service that quotes the key back, an error that prints a
    header). Four characters (key_ending) stay."""
    import re
    text = str(text)
    key = (key or "").strip()
    if len(key) < _KEY_PIECE:
        return text.replace(key, "[key]") if key else text
    text = text.replace(key, "[key]")
    pieces = {key[index:index + _KEY_PIECE] for index in range(len(key) - _KEY_PIECE + 1)}

    def hide(match):
        word = match.group(0)
        windows = (word[index:index + _KEY_PIECE] for index in range(len(word) - _KEY_PIECE + 1))
        return "[key]" if any(window in pieces for window in windows) else word
    return re.sub(r"[A-Za-z0-9_\-+/=.]{%d,}" % _KEY_PIECE, hide, text)


class _HideKeyFilter:
    """A logging filter that rewrites a record's message, traceback and stack so the key is not in them."""

    def __init__(self, key: str):
        self.key = key

    def filter(self, record):
        import logging
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001 - a record whose arguments do not format: its bare text
            message = str(record.msg)
        record.msg, record.args = hide_key(message, self.key), None
        if record.exc_info:
            record.exc_text = hide_key(logging.Formatter().formatException(record.exc_info), self.key)
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = hide_key(record.exc_text, self.key)
        if record.stack_info:
            record.stack_info = hide_key(record.stack_info, self.key)
        return True


class _KeyKeptOutOfLogs:
    """While a key is tested: the HTTP libraries' and the SDK's own debug lines are off (their tracebacks would
    print a request's headers), and every handler of the root and "cutroom" loggers hides the key from what it
    writes."""

    QUIET = ("anthropic", "httpx", "httpx2", "httpcore", "urllib3")

    def __init__(self, key: str):
        self.key = key
        self.levels: dict = {}
        self.handlers: list = []

    def __enter__(self):
        import logging
        for name in self.QUIET:
            logger = logging.getLogger(name)
            self.levels[name] = logger.level
            if logger.getEffectiveLevel() < logging.WARNING:
                logger.setLevel(logging.WARNING)
        if self.key:
            self.filter = _HideKeyFilter(self.key)
            for name in ("", "cutroom"):
                for handler in logging.getLogger(name).handlers:
                    handler.addFilter(self.filter)
                    self.handlers.append(handler)
        return self

    def __exit__(self, *_exc):
        import logging
        for handler in self.handlers:
            handler.removeFilter(self.filter)
        for name, level in self.levels.items():
            logging.getLogger(name).setLevel(level)
        return False


def _key_problem(provider_id: str, key: str) -> str:
    """Why a key is not sent at all ("" when it may be sent): empty, with a space or a character no key has, or not
    an API key (a Claude.ai sign-in token, an admin key)."""
    if not key:
        return f"Enter the API key first, then press Test API Key. {SUBSCRIPTION_NOTE.get(provider_id, '')}".strip()
    if any(char.isspace() for char in key) or not key.isascii() or not key.isprintable():
        return ("The key has a space, a line break or a character that no API key has (was something else copied "
                "with it?). Copy the key again. Nothing was sent.")
    if provider_id == "claude" and key.startswith(("sk-ant-oat", "sk-ant-sid")):
        return ("This is a Claude.ai sign-in token, not an API key. " + SUBSCRIPTION_NOTE["claude"] + " Make an API "
                "key there and paste it here. Nothing was sent.")
    if (provider_id == "claude" and key.startswith("sk-ant-admin")) or (
            provider_id == "openai" and key.startswith("sk-admin-")):
        return (f"This is an {SERVICES[provider_id]} admin key: it manages an organization and cannot ask a model "
                f"anything. Make a normal API key at {KEY_PAGES[provider_id]}. Nothing was sent.")
    return ""


def key_problem(provider_id: str, key: str) -> str:
    """Why a pasted key should not be kept or sent ("" when it may): Settings > Connections checks before it keeps
    one. An empty key is not a problem here (it disconnects)."""
    key = (key or "").strip()
    return _key_problem(provider_id, key) if key else ""


def _urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> tuple[int, str]:
    """One HTTP request: (status, body text). An HTTP error answer is returned, not raised; no network raises
    urllib's URLError / OSError / TimeoutError."""
    request = urllib.request.Request(url, data=body, method=method, headers={
        "Content-Type": "application/json", "User-Agent": USER_AGENT, **headers})
    opener = _DIRECT.open if _loopback(url) else urllib.request.urlopen
    try:
        with opener(request, timeout=timeout) as response:
            return int(response.status), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        try:
            text = error.read().decode("utf-8", "replace")[:4000]
        except OSError:
            text = ""
        return int(error.code), text


class _Offline(Exception):
    """No answer at all (no network, a firewall, a proxy, a timeout); ``reason`` in words."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _error_parts(text) -> dict:
    """{"message", "type", "code", "status", "reason"} of a service's JSON error body (Anthropic, OpenAI, Google);
    the text itself, short, when it is not JSON."""
    value = text
    if isinstance(text, (str, bytes)):
        try:
            value = json.loads(text)
        except ValueError:
            return {"message": " ".join(str(text).split())[:300]}
    parts: dict = {}
    if isinstance(value, dict):
        error = value.get("error")
        error = error if isinstance(error, dict) else {"message": error} if isinstance(error, str) else value
        parts["message"] = " ".join(str(error.get("message") or "").split())[:300]
        parts["type"] = str(error.get("type") or "")
        parts["code"] = str(error.get("code") or "")
        parts["status"] = str(error.get("status") or "")
        for detail in error.get("details") or []:
            if isinstance(detail, dict) and detail.get("reason"):
                parts["reason"] = str(detail["reason"])
    return parts


def _judge(provider_id: str, status: int, parts: dict, key: str, *, step: str, model: str = "",
           listed: int = 0) -> KeyCheck:
    """An error answer in plain English: wrong key, no credit, no API access, rate limit, busy, unknown model."""
    title = PROVIDERS[provider_id].title
    service = SERVICES.get(provider_id, title)
    page = KEY_PAGES.get(provider_id, "the provider's site")
    note = SUBSCRIPTION_NOTE.get(provider_id, "")
    said = parts.get("message", "")
    text = " ".join(str(parts.get(name, "")) for name in ("message", "type", "code", "status", "reason")).lower()
    quoted = f' ({service} said: "{said}")' if said else ""
    listed_words = f"the key is accepted ({listed} models listed), but " if step == "request" else ""

    def answer(kind, words, retryable=False):
        return KeyCheck(provider_id, False, kind, f"{title}: {words}", retryable=retryable)

    if provider_id == "gemini" and ("api_key_invalid" in text or "api key not valid" in text
                                    or "api key expired" in text):
        status = 401  # Google answers a wrong key with 400 INVALID_ARGUMENT.
    if status == 401 or "authentication_error" in text or "invalid_api_key" in text:
        if "member of an organization" in text or "no_organization" in text:
            return answer("no_api_access", "this OpenAI account has no API access yet (the key belongs to no API "
                                           f"organization). {note}")
        return answer("wrong_key", f"{service} did not accept {key_ending(key)}: it is wrong, was deleted, or was "
                                   f"copied only in part. Copy it again from {page} (a new key is shown only once, "
                                   f"when it is made). {note}")
    if provider_id == "gemini" and "quota" in text and "limit: 0" in text:
        return answer("no_credit", f"{listed_words}this key has no free quota for the model '{model}'{quoted}. "
                                   "Choose a Flash model (they have a free tier), or turn on billing for the key in "
                                   f"{page}. {note}")
    if (status == 402 or "billing_error" in text or "credit balance" in text or "insufficient_quota" in text
            or "billing_disabled" in text or "prepayment" in text):
        return answer("no_credit", f"{listed_words}this {service} account cannot pay for API use: it has no API "
                                   f"credit, or its spending limit is used up{quoted}. Add credit or billing at "
                                   f"{page}; it can take a few minutes to start working. {note}")
    if status == 403 or "permission" in text or "service_disabled" in text or "location is not supported" in text \
            or "unsupported_country" in text or "not available in your country" in text:
        if "unsupported_country" in text or "location is not supported" in text or "your country" in text:
            words = f"{service} does not offer its API in this country or region{quoted}."
        elif "service_disabled" in text or "has not been used in project" in text:
            words = (f"the Gemini API is switched off for this key's Google Cloud project{quoted}. Make a new key in "
                     f"{page}, which switches it on.")
        else:
            words = (f"{service} does not let this key use the API here{quoted}. Check the key's project or "
                     f"workspace and its limits at {page}.")
        return answer("no_api_access", f"{listed_words}{words} {note}".strip())
    if status == 404 or "not_found" in text or "model_not_found" in text:
        if step == "request":
            return answer("unknown_model", f"the key is accepted ({listed} models listed), but {service} does not "
                                           f"know the model '{model}', or this key may not use it{quoted}. Choose one "
                                           "from the Model list (filled now) and test again.")
        return answer("refused", f"{service} answered 404 at its model list{quoted}. Check the address.")
    if status == 429 or "rate_limit" in text or "resource_exhausted" in text:
        return answer("rate_limit", f"{listed_words}{service} says this key made too many requests just now: a rate "
                                    f"limit, or the free tier's daily quota{quoted}. Wait a minute and test again; "
                                    "the key itself may be fine.", True)
    if status in BUSY_CODES or status >= 500:
        return answer("busy", f"{listed_words}{service} is busy or has a problem right now ({status}){quoted}. This "
                              "says nothing about your key: test again in a minute.", True)
    return answer("refused", f"{listed_words}{service} refused the test ({status}){quoted}.")


def _offline(provider_id: str, reason: str) -> KeyCheck:
    title = PROVIDERS[provider_id].title
    service = SERVICES.get(provider_id, title)
    return KeyCheck(provider_id, False, "no_network",
                    f"{title}: Cutroom could not reach {service} ({reason}). Is this PC online? A firewall or a proxy "
                    "may block it. The key was not checked; test again when the connection works.", retryable=True)


def _reason(error) -> str:
    reason = getattr(error, "reason", None) or error
    if isinstance(reason, TimeoutError) or isinstance(error, TimeoutError) or "timed out" in str(reason).lower():
        return f"no answer within {KEY_TEST_TIMEOUT_S:.0f} seconds"
    return " ".join(str(reason).split())[:160] or type(error).__name__


def _http_check(provider_id: str, endpoint: str, model: str, key: str, transport, timeout: float) -> KeyCheck:
    """OpenAI and Gemini over plain HTTP: the model list, then one tiny request."""
    if provider_id == "gemini":
        base = GeminiProvider.BASE
        headers = {"x-goog-api-key": key}
        list_url = f"{base}/models?pageSize=1000"
        model = model.removeprefix("models/")
        request_url = f"{base}/models/{urllib.parse.quote(model, safe='-._')}:generateContent"
        body = {"contents": [{"role": "user", "parts": [{"text": KEY_TEST_PROMPT}]}],
                "generationConfig": {"maxOutputTokens": KEY_TEST_TOKENS}}
    else:
        base = (endpoint or PROVIDERS[provider_id].endpoint).rstrip("/")
        headers = {"Authorization": f"Bearer {key}"}
        list_url = f"{base}/models"
        request_url = f"{base}/chat/completions"
        body = {"model": model, "messages": [{"role": "user", "content": KEY_TEST_PROMPT}],
                "max_completion_tokens": KEY_TEST_TOKENS}

    def call(method, url, payload=None):
        try:
            return transport(method, url, headers, None if payload is None else json.dumps(payload).encode("utf-8"),
                             timeout)
        except (urllib.error.URLError, OSError, TimeoutError) as error:
            raise _Offline(_reason(error)) from None

    not_theirs = KeyCheck(provider_id, False, "refused", f"{PROVIDERS[provider_id].title}: the answer was not the "
                          "provider's (a proxy or a sign-in page of this network?). The key was not checked.")
    status, text = call("GET", list_url)
    if status != 200:
        return _judge(provider_id, status, _error_parts(text), key, step="list")
    try:
        data = json.loads(text)
    except ValueError:
        return not_theirs
    if not isinstance(data, dict):
        return not_theirs
    if provider_id == "gemini":
        models = sorted(item["name"].split("/", 1)[-1] for item in data.get("models", [])
                        if isinstance(item, dict) and item.get("name")
                        and "generateContent" in item.get("supportedGenerationMethods", []))
    else:
        models = sorted(item["id"] for item in data.get("data", []) if isinstance(item, dict) and item.get("id"))
    status, text = call("POST", request_url, body)
    if status != 200:
        return _with_models(_judge(provider_id, status, _error_parts(text), key, step="request", model=model,
                                   listed=len(models)), models)
    try:
        json.loads(text)
    except ValueError:
        return not_theirs
    return _works(provider_id, key, model, models)


def _with_models(check: KeyCheck, models) -> KeyCheck:
    from dataclasses import replace
    return replace(check, models=tuple(models))


def _works(provider_id: str, key: str, model: str, models) -> KeyCheck:
    title = PROVIDERS[provider_id].title
    return KeyCheck(provider_id, True, "works",
                    f"{title}: {key_ending(key)} works. {len(models)} models listed, and a one-line test request to "
                    f"{model} was answered, so this account can use the API. (The test cost less than a tenth of a "
                    "US cent on the usual models.)", tuple(models))


def _claude_check(model: str, key: str, transport, timeout: float) -> KeyCheck:
    """Claude through the official SDK (no retries): the model list, then one tiny request. ``transport`` (tests)
    answers in place of the network through an httpx MockTransport."""
    try:
        import anthropic
    except ImportError:
        return KeyCheck("claude", False, "failed", f"{PROVIDERS['claude'].title}: the Claude connector is missing "
                        "(the anthropic package). Reinstall Cutroom.")
    options = {}
    if transport is not None:
        import httpx2

        def handler(request):
            try:
                status, text = transport(request.method, str(request.url), dict(request.headers),
                                         request.content or None, timeout)
            except (urllib.error.URLError, OSError, TimeoutError) as error:
                raise httpx2.ConnectError(_reason(error), request=request) from None
            return httpx2.Response(status, content=text.encode("utf-8"),
                                   headers={"content-type": "application/json"})
        options["http_client"] = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    client = anthropic.Anthropic(api_key=key, timeout=timeout, max_retries=0, **options)
    step, models = "list", []
    try:
        models = sorted(item.id for item in client.models.list(limit=1000))
        step = "request"
        client.messages.create(model=model, max_tokens=KEY_TEST_TOKENS,
                               messages=[{"role": "user", "content": KEY_TEST_PROMPT}])
    except anthropic.APIConnectionError as error:
        return _offline("claude", "no answer in time" if isinstance(error, anthropic.APITimeoutError)
                        else _reason(getattr(error, "__cause__", None) or error))
    except anthropic.APIStatusError as error:
        parts = _error_parts(getattr(error, "body", None) or {})
        return _with_models(_judge("claude", int(error.status_code), parts, key, step=step, model=model,
                                   listed=len(models)), models)
    finally:
        client.close()
    return _works("claude", key, model, models)


def check_key(provider_id: str, *, key: str = "", model: str = "", endpoint: str = "", transport=None,
             timeout: float = KEY_TEST_TIMEOUT_S) -> KeyCheck:
    """Model Settings > Test API Key (or Test Connection): a KeyCheck, never an exception. Claude, Gemini and OpenAI:
    the key checked as described above; a server on this PC (Ollama, LM Studio, another compatible server): its
    model list. Cutroom's own local model is not asked (it runs only while a plan needs it). ``transport(method,
    url, headers, body, timeout) -> (status, text)`` replaces the network (tests)."""
    info = PROVIDERS.get(provider_id)
    key = (key or "").strip()
    with _KeyKeptOutOfLogs(key):
        return _check_key(info, provider_id, key, model, endpoint, transport, timeout)


def _check_key(info, provider_id: str, key: str, model: str, endpoint: str, transport, timeout: float) -> KeyCheck:
    try:
        if info is None or provider_id in ("local", NO_MODEL):
            title = info.title if info else provider_id
            check = KeyCheck(provider_id, False, "not_sent", f"{title}: nothing to test here.")
        elif not info.needs_key:
            check = _server_check(info, endpoint, model, key)
        elif _key_problem(provider_id, key):
            check = KeyCheck(provider_id, False, "not_sent", f"{info.title}: {_key_problem(provider_id, key)}")
        else:
            model = (model or "").strip() or info.model
            if provider_id == "claude":
                check = _claude_check(model, key, transport, timeout)
            else:
                check = _http_check(provider_id, endpoint, model, key, transport or _urllib_transport, timeout)
    except _Offline as error:
        check = _offline(provider_id, error.reason)
    except Exception as error:  # noqa: BLE001 - never raised: its text or traceback could carry the key
        check = KeyCheck(provider_id, False, "failed", f"{info.title if info else provider_id}: the test could not "
                         f"run ({type(error).__name__}). Try again; if it keeps failing, restart Cutroom.")
    import logging
    from dataclasses import replace
    check = replace(check, message=hide_key(check.message, key))
    logging.getLogger("cutroom").info("Test API Key: %s, %s.", provider_id, check.kind)  # The kind only.
    return check


def _server_check(info: ProviderInfo, endpoint: str, model: str, key: str) -> KeyCheck:
    """Test Connection for a server on this PC (or another compatible server): its model list."""
    try:
        models = make(info.id, endpoint=endpoint, model=model, key=key).models(timeout=10)
    except ProviderError as error:
        return KeyCheck(info.id, False, "no_network", f"{info.title}: {error}", retryable=error.retryable)
    words = f"connected, {len(models)} model(s)." if models else "connected, but no model is loaded."
    chosen = (model or "").strip()
    if info.id == "ollama" and chosen and _ollama_key("", chosen)[1] not in {_ollama_key("", name)[1]
                                                                             for name in models}:
        words += " " + ollama_pull_sentence(chosen)  # The chosen model is not there yet: the command to get it.
    return KeyCheck(info.id, True, "works", f"{info.title}: {words}", tuple(models))


__all__ = ["AISettings", "IMAGE_SIDE", "KeyCheck", "MAX_IMAGES", "NOTICES", "NO_MODEL", "NoModelProvider",
           "PAID_OUTPUT_CAP", "PROVIDERS",
           "Provider", "ProviderError", "ProviderInfo", "RANK_TASK", "ROLE_TASK", "WHAT_LEAVES", "WHAT_LEAVES_FRAMES",
           "ask_consent", "consent_question", "hide_key", "key_ending", "key_problem", "make", "model_can_see",
           "parse_json", "prepare_images", "check_key", "ollama_pull_sentence", "LIGHT_MODELS", "UsageMeter",
           "current_purpose", "metering", "purpose", "record_request", "request_model", "usage_totals"]
