"""Generate a B-roll picture (or a short video draft) with the owner's Gemini key (deep research of 13 November 2026,
report 03 section 2.8; combined report rank 25: "the Islamic generation gate, then a generation adapter").

The order of one request (Generator.run), nothing spent before step 6:
  1. The gate (generation_gate.check_prompt): a refused subject stops here, with the reason in plain words.
  2. The model: from model_catalog's dated table (MODEL rows of the kind with a unit price for the quality); a
     model that has stopped working is refused with one sentence naming its replacement.
  3. The video's AI mode (ai_budget.VideoLedger): only Paid or Mixed; a Local video is told so, never switched.
  4. The key: the Gemini key of Settings > Connections (connections.Connections -> AISettings -> secret_store).
  5. The estimate (ai_budget.estimate_units: a picture, or seconds of video at the quality's price) and the
     budget: ai_budget.Guard.before stops before anything is sent when it could pass the video's budget.
  6. The request: GeminiService through ai_providers' own request path (_request: retries of a busy service,
     errors in plain words). Guard.after records it on the video's ledger as its own "generate" line.
  7. The result check (ResultCheck): letters, faces (when the face model is on this PC) and the content policy's
     classifier (when present). A refused result is deleted and never placed; what it cost is said.
  8. The asset library: the file is copied in with the licence "Generated" and its provenance (provider, model id,
     prompt, date, quality, cost, "SynthID expected"), so the Publishing AI-disclosure check sees it on the
     timeline (checks.ai_disclosure: a library file whose licence is "Generated").
Draft first: "draft" is the cheap quality (a 1K picture, 360p video); "Make it final" (draft_id) sends the same
prompt with the draft as the reference at full quality (a 2K picture, 720p video) and switches every clip of the
draft to the final in one undo.

The command media.generate (Editor.generate_media; owner-only: auto_plan.NOT_FOR_MODELS, it spends money) places the
result on the timeline in ONE undo: a new Media Bin item and a clip on a free video track (a new "Generated" track
when none is free), its sound off, never over a protected range (recitation). The window generates on a worker and
then calls the command with ``library_id`` (placing only). Tests and the command's fixture use FakeService: no
network.
"""

from __future__ import annotations

import logging
import base64
from dataclasses import dataclass, field
from pathlib import Path
import struct
import time
import urllib.error
import urllib.request
import uuid
import zlib

import ai_budget
import ai_providers
import connections
import generation_gate
import model_catalog

PROVIDER = "gemini"
LICENCE = "Generated"
LICENCE_URL = "https://ai.google.dev/gemini-api/terms"
KINDS = ("image", "video")
QUALITIES = ("draft", "final")
ASPECTS = ("16:9", "9:16", "1:1")
SECONDS = (3, 8)            # A generated B-roll shot (Omni makes 3-15 s; B-roll inserts last 2-4 s).
DEFAULT_SECONDS = 5
TRACK_NAME = "Generated"
# The unit priced in model_catalog for each kind and quality (cheap draft first, then "make it final").
QUALITY_UNITS = {"image": {"draft": "image", "final": "image_2k"},
                 "video": {"draft": "second_360p", "final": "second"}}
QUALITY_SIZES = {"image": {"draft": "1K", "final": "2K"}, "video": {"draft": "360p", "final": "720p"}}
QUALITY_WORDS = {"draft": "Draft (cheap)", "final": "Final (full quality)"}
# How the requests are shaped: ONE dated table. The picture request is the one the Asset Hub already sends
# (extensions/asset-hub/hub.py _gemini_picture); the documentation pages below were NOT re-read on this date, so
# each shape is unverified until a real request with the owner's key works.
REQUESTS_READ = "2026-11-13"
REQUEST_SHAPES = {
    "image": ("POST models/<id>:generateContent, responseModalities [\"IMAGE\"], imageConfig {aspectRatio, "
              "imageSize}; the picture comes back as inlineData",
              "https://ai.google.dev/gemini-api/docs/image-generation",
              "imageSize \"2K\" is documented for Gemini 3 Pro Image; for Nano Banana 2.1 it is unverified."),
    "video": ("POST models/<id>:predictLongRunning, then GET the operation until done; the video comes back as a "
              "file to download (or inline bytes)", "https://ai.google.dev/gemini-api/docs/video",
              "This is Veo's documented shape; Gemini Omni 1.2's own request page was not read (unverified)."),
}
POLL_S = 5.0                # A video operation is asked again after this long ...
VIDEO_WAIT_S = 600.0        # ... for at most this long.
REQUEST_TIMEOUT_S = 300.0


class GenerateError(ValueError):
    """A generation request was refused or failed; the text is plain English and never holds a key."""


# ----------------------------------------------------------------------------- the service (Gemini)
def _picture_from(data) -> tuple[bytes, str]:
    candidates = data.get("candidates") if isinstance(data, dict) else None
    blocked = ((data.get("promptFeedback") or {}).get("blockReason") if isinstance(data, dict) else "") or ""
    if blocked:
        raise GenerateError(f"Gemini refused the description ({blocked}). Nothing was made.")
    parts = (((candidates or [{}])[0] or {}).get("content") or {}).get("parts") or []
    for part in parts:
        inline = (part.get("inlineData") or part.get("inline_data")) if isinstance(part, dict) else None
        if inline and inline.get("data"):
            mime = str(inline.get("mimeType") or inline.get("mime_type") or "image/png").lower()
            return base64.b64decode(inline["data"]), (".jpg" if "jpeg" in mime or "jpg" in mime else ".png")
    reason = ((candidates or [{}])[0] or {}).get("finishReason") if candidates else "no answer"
    raise GenerateError(f"Gemini sent no picture ({reason or 'no picture'}).")


class GeminiService:
    """Pictures and short videos from Gemini with the owner's key, through ai_providers' request path."""

    BASE = ai_providers.GeminiProvider.BASE

    def __init__(self, key: str, *, request=None, download=None, sleep=time.sleep, poll_s: float = POLL_S,
                 wait_s: float = VIDEO_WAIT_S):
        self._key = key
        self._request = request or ai_providers._request
        self._download = download or self._fetch
        self._sleep = sleep
        self._poll_s = poll_s
        self._wait_s = wait_s

    def _headers(self) -> dict:
        return {"x-goog-api-key": self._key}

    def image(self, model: str, prompt: str, *, aspect: str, size: str, reference: bytes | None = None,
              cancel=None) -> tuple[bytes, str]:
        parts = []
        if reference:
            parts.append({"inline_data": {"mime_type": "image/png" if reference[:4] == b"\x89PNG" else "image/jpeg",
                                          "data": base64.b64encode(reference).decode("ascii")}})
        parts.append({"text": prompt})
        body = {"contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseModalities": ["IMAGE"],
                                     "imageConfig": {"aspectRatio": aspect, "imageSize": size}}}
        data = self._request(f"{self.BASE}/models/{model}:generateContent", body=body, headers=self._headers(),
                             timeout=REQUEST_TIMEOUT_S)
        return _picture_from(data)

    def video(self, model: str, prompt: str, *, aspect: str, seconds: int, size: str, reference: bytes | None = None,
              cancel=None) -> tuple[bytes, str]:
        instance = {"prompt": prompt}
        if reference:
            instance["video"] = {"bytesBase64Encoded": base64.b64encode(reference).decode("ascii"),
                                 "mimeType": "video/mp4"}
        body = {"instances": [instance], "parameters": {"aspectRatio": aspect, "resolution": size,
                                                        "durationSeconds": int(seconds), "sampleCount": 1}}
        operation = self._request(f"{self.BASE}/models/{model}:predictLongRunning", body=body,
                                  headers=self._headers(), timeout=REQUEST_TIMEOUT_S)
        waited = 0.0
        while isinstance(operation, dict) and not operation.get("done"):
            name = str(operation.get("name") or "")
            if not name:
                raise GenerateError("Gemini did not start the video (no operation name came back).")
            if cancel is not None and cancel.is_set():
                raise GenerateError("Cancelled while Gemini was making the video; it may still be charged.")
            if waited >= self._wait_s:
                raise GenerateError(f"Gemini did not finish the video within {self._wait_s / 60:.0f} minutes.")
            self._sleep(self._poll_s)
            waited += self._poll_s
            operation = self._request(f"{self.BASE}/{name}", headers=self._headers(), timeout=REQUEST_TIMEOUT_S)
        if not isinstance(operation, dict):
            raise GenerateError("Gemini sent an answer Cutroom does not understand.")
        if operation.get("error"):
            message = str((operation["error"] or {}).get("message") or "an error")[:300]
            raise GenerateError(f"Gemini could not make the video: {message}")
        response = operation.get("response") or {}
        samples = ((response.get("generateVideoResponse") or response).get("generatedSamples")
                   or response.get("generatedVideos") or [])
        for sample in samples:
            video = (sample or {}).get("video") or {}
            if video.get("bytesBase64Encoded"):
                return base64.b64decode(video["bytesBase64Encoded"]), ".mp4"
            if video.get("uri"):
                return self._download(str(video["uri"])), ".mp4"
        raise GenerateError("Gemini sent no video (it may have filtered the description).")

    def _fetch(self, url: str) -> bytes:
        request = urllib.request.Request(url, headers={**self._headers(), "User-Agent": ai_providers.USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_S) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            raise GenerateError(f"The finished video could not be downloaded ({error.code}).") from None
        except (urllib.error.URLError, OSError) as error:
            raise GenerateError(f"The finished video could not be downloaded ({getattr(error, 'reason', error)}).") \
                from None


# ----------------------------------------------------------------------------- the stand-in (tests, fixture)
_FIXTURE_SIZES = {"16:9": (64, 36), "9:16": (36, 64), "1:1": (48, 48)}


def fixture_png(aspect: str = "16:9") -> bytes:
    """A small sky-blue gradient PNG (no letters, no faces): what FakeService returns."""
    width, height = _FIXTURE_SIZES.get(aspect, (64, 36))
    rows = []
    for y in range(height):
        shade = 120 + (y * 100) // max(1, height - 1)
        rows.append(b"\x00" + bytes((shade // 2, shade - 20, min(255, shade + 60))) * width)

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
            + chunk(b"IEND", b""))


class FakeService:
    """Stands in for GeminiService: nothing is sent; every call is recorded (``calls``). ``picture`` / ``video``:
    the bytes to return (a sky gradient PNG by default; no video unless given)."""

    def __init__(self, picture: bytes | None = None, video: bytes | None = None, error: Exception | None = None):
        self.picture = picture
        self.video_bytes = video
        self.error = error
        self.calls = []

    def image(self, model, prompt, *, aspect, size, reference=None, cancel=None):
        self.calls.append({"kind": "image", "model": model, "prompt": prompt, "aspect": aspect, "size": size,
                           "reference": bool(reference)})
        if self.error is not None:
            raise self.error
        return (self.picture or fixture_png(aspect)), ".png"

    def video(self, model, prompt, *, aspect, seconds, size, reference=None, cancel=None):
        self.calls.append({"kind": "video", "model": model, "prompt": prompt, "aspect": aspect, "size": size,
                           "seconds": seconds, "reference": bool(reference)})
        if self.error is not None:
            raise self.error
        if self.video_bytes is None:
            raise GenerateError("The stand-in service has no video.")
        return self.video_bytes, ".mp4"


class MemorySecrets:
    """A key store in memory (secret_store.Secrets' shape) for tests and the fixture: never the owner's keys."""

    def __init__(self, keys: dict | None = None):
        self.keys = dict(keys or {})

    def get(self, name: str) -> str:
        return self.keys.get(name, "")

    def set(self, name: str, value: str) -> str:
        if value:
            self.keys[name] = value
        else:
            self.keys.pop(name, None)
        return "memory"

    def delete(self, name: str) -> None:
        self.keys.pop(name, None)

    def names(self) -> list:
        return sorted(self.keys)

    def where(self, name: str = "") -> str:
        return "memory (a test)"


# ----------------------------------------------------------------------------- the result check
def picture_size(path) -> tuple[int, int]:
    """(width, height) of a PNG or JPEG file from its header; (0, 0) when it cannot be told."""
    try:
        data = Path(path).read_bytes()[:65536]
    except OSError:
        return 0, 0
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"\xff\xd8":
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            length = struct.unpack(">H", data[index + 2:index + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2):
                height, width = struct.unpack(">HH", data[index + 5:index + 9])
                return width, height
            index += 2 + length
    return 0, 0


class ResultCheck:
    """The local checks of a generated file before it is used: letters (burned_text, no model), faces (the face
    model, when this PC has it) and the content policy's classifier (when present). Models come from the data
    folder only (<data>/models), so a test never reads the owner's."""

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)

    def problem(self) -> str:
        """Why nothing can be checked here ("" when it can): asked BEFORE any money is spent."""
        import burned_text
        if not burned_text.available():
            return ("Cutroom checks every generated picture for letters with the OpenCV add-on, which is missing on "
                    "this PC. Nothing was sent.")
        return ""

    def _letters(self):
        import burned_text
        return burned_text.text_boxes if burned_text.available() else None

    def _faces(self):
        try:
            import tracking
            model = tracking.face_model_available(self.data_dir)
        except Exception as quiet_error:  # noqa: BLE001 - no face check without the model
            logging.getLogger("cutroom").warning(
                'The face check of generated pictures is off (the face model failed): %s', quiet_error)
            return None
        if model is None:
            return None
        import onnx_runtime

        def count(picture) -> int:
            height, width = picture.shape[:2]
            detector = onnx_runtime.face_detector(model, (width, height), tracking.FACE_SCORE, 0.3, 5000)
            _count, faces = detector.detect(picture)
            return 0 if faces is None else len(faces)
        return count

    def _nsfw(self):
        try:
            import content_policy
            classifier = content_policy.OpenNsfw(self.data_dir / "models")
        except Exception as quiet_error:  # noqa: BLE001
            logging.getLogger("cutroom").warning(
                'The nudity check of generated pictures is off (the classifier failed): %s', quiet_error)
            return None
        return classifier.score if classifier.available() else None

    def pictures(self, path: Path, kind: str, seconds: int) -> list:
        import numpy as np
        import cv2
        if kind == "image":
            picture = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
            return [] if picture is None else [picture]
        import content_policy
        return [picture for _at, picture in content_policy.sample_frames(path, int(seconds) * 1000, False)]

    def __call__(self, path, kind: str, *, seconds: int = 0, switches: dict | None = None):
        pictures = self.pictures(Path(path), kind, seconds)
        if not pictures:
            return generation_gate.Verdict(False, [generation_gate.Hit(
                "unreadable", "Unreadable result", generation_gate.NEVER,
                "Cutroom could not read the result to check it, so it is not used.", Path(path).name)])
        letters, faces, nsfw = self._letters(), self._faces(), self._nsfw()
        notes = []
        for picture in pictures:
            verdict = generation_gate.check_picture(picture, letters=letters, faces=faces, nsfw=nsfw,
                                                    switches=switches)
            if not verdict.allowed:
                return verdict
            notes = verdict.notes
        return generation_gate.Verdict(True, [], [], notes)


# ----------------------------------------------------------------------------- the adapter
@dataclass
class Plan:
    """Everything known before any money is spent."""
    kind: str
    quality: str
    aspect: str
    seconds: int
    model: str
    unit: str
    amount: float
    estimate: ai_budget.Estimate
    gate: generation_gate.Verdict
    prompt: str                        # the owner's words
    sent: str                          # what goes to the model
    draft: dict | None = None          # "Make it final": the draft's library record
    notes: list = field(default_factory=list)

    def words(self) -> str:
        what = (f"one {QUALITY_SIZES[self.kind][self.quality]} picture" if self.kind == "image"
                else f"{self.seconds} s of {QUALITY_SIZES[self.kind][self.quality]} video")
        return f"{what} from {self.model}: {self.estimate.words()}"


def default_model(kind: str, quality: str = "final", today: str | None = None) -> str:
    """The newest working Gemini model of ``kind`` with a price for both qualities (model_catalog), "" when none."""
    units = set(QUALITY_UNITS.get(kind, {}).values())
    listed = [row.id for row in model_catalog.rows(PROVIDER, kind)
              if units <= set(row.unit_prices()) and not model_catalog.is_retired(row, today)]
    return model_catalog.pick_newest(kind, listed, today) if listed else ""


def video_available(today: str | None = None) -> bool:
    """Short video drafts only while the table has a working video model with both prices."""
    return bool(default_model("video", today=today))


class Generator:
    """One data folder's generation: the gate, the model table, the video's mode and budget, the key, the service,
    the result check and the asset library. ``service_factory(key)`` makes the service (GeminiService; tests:
    a FakeService); ``checker`` replaces ResultCheck (tests)."""

    def __init__(self, data_dir, *, settings: ai_providers.AISettings | None = None, service_factory=None,
                 library=None, checker=None, today: str | None = None, rules=None):
        from asset_library import AssetLibrary
        self.data_dir = Path(data_dir)
        self.connections = connections.Connections(self.data_dir, settings)
        self.ledger = self.connections.ledger
        self.library = library if library is not None else AssetLibrary(self.data_dir)
        self.service_factory = service_factory or (lambda key: GeminiService(key))
        self.checker = checker if checker is not None else ResultCheck(self.data_dir)
        self._today = today
        self.rules = rules

    def today(self) -> str:
        return self._today or time.strftime("%Y-%m-%d")

    # -- the steps before money
    def model_for(self, kind: str, quality: str, model: str = "") -> tuple[str, str]:
        """(the model id, a note) or GenerateError: a stopped model names its replacement."""
        today = self.today()
        unit = QUALITY_UNITS[kind][quality]
        if not model:
            chosen = default_model(kind, quality, today)
            if not chosen:
                raise GenerateError(f"Cutroom's model table (checked {model_catalog.CHECKED}) has no working "
                                    f"{kind} model with a price. Nothing was sent.")
            return chosen, ""
        row = model_catalog.find(model, PROVIDER)
        if row is None:
            raise GenerateError(f"'{model}' is not a Gemini model in Cutroom's table (checked "
                                f"{model_catalog.CHECKED}), so its price is unknown. Nothing was sent.")
        if model_catalog.is_retired(row, today):
            use, _words = model_catalog.current(row.id, today, PROVIDER)
            instead = f" Use {use.id} instead." if use is not None else ""
            raise GenerateError(f"{row.id} stopped working on {model_catalog.date_words(row.retired)}.{instead} "
                                "Nothing was sent.")
        if row.kind != kind:
            raise GenerateError(f"{row.id} makes {row.kind}, not {kind}. Nothing was sent.")
        if model_catalog.price(row.id, unit, today, PROVIDER) is None:
            raise GenerateError(f"{row.id} has no price for {model_catalog.UNITS[unit]} in Cutroom's table. "
                                "Nothing was sent.")
        _row, warning = model_catalog.current(row.id, today, PROVIDER)
        return row.id, warning

    def draft_record(self, draft_id: str) -> dict:
        try:
            record = self.library.get(draft_id)
        except ValueError:
            raise GenerateError("That draft is no longer in the asset library.") from None
        generation = record.get("generation") or {}
        if (record.get("provenance") or {}).get("license") != LICENCE or not generation.get("prompt"):
            raise GenerateError("Only a picture or video Cutroom generated can be made final.")
        if generation.get("quality") == "final":
            raise GenerateError("This one is already final.")
        return record

    def plan(self, project_id: str, prompt: str = "", *, kind: str = "image", quality: str = "draft",
             aspect: str = "16:9", seconds: int = DEFAULT_SECONDS, model: str = "", draft_id: str = "") -> Plan:
        """Steps 1-5 of the module text, without sending anything. GenerateError says why it cannot be done."""
        draft = None
        if draft_id:
            draft = self.draft_record(draft_id)
            info = draft["generation"]
            prompt, kind, aspect = info["prompt"], info.get("kind", "image"), info.get("aspect", aspect)
            seconds, model, quality = int(info.get("seconds") or seconds), info.get("model", model), "final"
        if kind == "sound":
            raise GenerateError("Generated sound effects wait for your decision (deferred on 6 November): use your "
                                "own sound library for now.")
        if kind not in KINDS:
            raise GenerateError(f"Generate a picture or a video ({', '.join(KINDS)}), not '{kind}'.")
        if quality not in QUALITIES:
            raise GenerateError(f"The quality is draft or final, not '{quality}'.")
        if aspect not in ASPECTS:
            raise GenerateError(f"The shape is one of {', '.join(ASPECTS)}, not '{aspect}'.")
        if kind == "video" and not SECONDS[0] <= int(seconds) <= SECONDS[1]:
            raise GenerateError(f"A generated shot lasts {SECONDS[0]} to {SECONDS[1]} seconds.")
        switches = generation_gate.read_switches(self.data_dir)
        gate = generation_gate.check_prompt(prompt, kind, switches=switches, rules=self.rules)
        if not gate.allowed:
            raise GenerateError(gate.reason)
        model_id, warning = self.model_for(kind, quality, model)
        mode = self.ledger.read(project_id)["mode"]
        if mode not in ("paid", "mixed"):
            said = ai_budget.MODE_TITLES.get(mode or "", "")
            raise GenerateError(("Generation needs a paid AI, and this video is Local." if said else
                                 "Generation needs a paid AI, and this video has no AI mode yet.")
                                + " Choose Paid or Mixed for this video in Auto Edit > Model Settings > Advanced. "
                                  "Nothing was sent.")
        if not self.connections.settings.key(PROVIDER):
            raise GenerateError("Gemini is not connected: Settings > Connections > Gemini > Connect, and paste your "
                                "key. Nothing was sent.")
        problem = self.checker.problem() if hasattr(self.checker, "problem") else ""
        if problem:
            raise GenerateError(problem)
        unit = QUALITY_UNITS[kind][quality]
        amount = 1.0 if kind == "image" else float(int(seconds))
        guess = ai_budget.estimate_units(PROVIDER, model_id, unit, amount, task="generate", when=self.today())
        notes = [note for note in (warning, guess.note) if note] + list(gate.notes)
        return Plan(kind, quality, aspect, int(seconds), model_id, unit, amount, guess, gate, prompt.strip(),
                    gate.prompt, draft, notes)

    # -- the request
    def run(self, project_id: str, prompt: str = "", *, kind: str = "image", quality: str = "draft",
            aspect: str = "16:9", seconds: int = DEFAULT_SECONDS, model: str = "", draft_id: str = "", ask=None,
            cancel=None, name: str = "") -> dict:
        """Steps 1-8: the generated file in the asset library. Returns {"library_id", "path", "kind", "quality",
        "model", "usd", "estimate", "prompt", "aspect", "seconds", "width", "height", "notes", "draft_of"}."""
        plan = self.plan(project_id, prompt, kind=kind, quality=quality, aspect=aspect, seconds=seconds, model=model,
                         draft_id=draft_id)
        guard = ai_budget.Guard(self.ledger, project_id, ask=ask, name=name)
        try:
            guard.before(plan.estimate)
        except ai_budget.BudgetStop as stop:
            raise GenerateError(str(stop)) from None
        key = self.connections.settings.key(PROVIDER)
        service = self.service_factory(key)
        reference = None
        if plan.draft is not None:
            reference = Path(self.library.path(plan.draft)).read_bytes()
        size = QUALITY_SIZES[plan.kind][plan.quality]
        try:
            if plan.kind == "image":
                data, suffix = service.image(plan.model, plan.sent, aspect=plan.aspect, size=size,
                                             reference=reference, cancel=cancel)
            else:
                data, suffix = service.video(plan.model, plan.sent, aspect=plan.aspect, seconds=plan.seconds,
                                             size=size, reference=reference, cancel=cancel)
        except ai_providers.ProviderError as error:
            raise GenerateError(f"Gemini could not make it: {ai_providers.hide_key(str(error), key)}") from None
        spent = guard.after(plan.estimate, None)
        work = self.data_dir / "generated" / "work"
        work.mkdir(parents=True, exist_ok=True)
        path = work / f"{uuid.uuid4().hex}{suffix}"
        path.write_bytes(data)
        try:
            verdict = self.checker(path, plan.kind, seconds=plan.seconds,
                                   switches=generation_gate.read_switches(self.data_dir))
            if not verdict.allowed:
                found = "; ".join(f"{hit.title} ({hit.word})" for hit in verdict.refused) or "a check failed"
                raise GenerateError(f"The {'picture' if plan.kind == 'image' else 'video'} came back with {found}, so "
                                    f"it is not used. It cost {ai_budget.usd(plan.estimate.likely_usd)}. Try "
                                    "another description.")
            record = self._save(path, plan, name)
        finally:
            path.unlink(missing_ok=True)
        width, height = picture_size(self.library.path(record)) if plan.kind == "image" else (0, 0)
        return {"library_id": record["id"], "path": str(self.library.path(record)), "kind": plan.kind,
                "quality": plan.quality, "model": plan.model, "usd": round(plan.estimate.likely_usd, 6),
                "estimate": plan.estimate.words(), "prompt": plan.prompt, "aspect": plan.aspect,
                "seconds": plan.seconds, "width": width, "height": height, "spent_usd": spent,
                "notes": plan.notes + list(verdict.notes), "draft_of": plan.draft["id"] if plan.draft else ""}

    def _save(self, path: Path, plan: Plan, name: str = "") -> dict:
        today = self.today()
        title = (name or f"Generated: {plan.prompt}")[:120]
        provenance = {"source": f"Gemini ({plan.model})", "author": "", "license": LICENCE, "url": "",
                      "credit": f"Made with {plan.model} (Google), {today}", "licence_url": LICENCE_URL,
                      "source_id": plan.model, "use": "commercial"}
        generation = {"provider": PROVIDER, "model": plan.model, "prompt": plan.prompt, "sent": plan.sent,
                      "date": today, "kind": plan.kind, "quality": plan.quality, "aspect": plan.aspect,
                      "seconds": plan.seconds if plan.kind == "video" else 0, "usd": round(plan.estimate.likely_usd, 6),
                      "synthid": "expected (Google marks every output)", "sound": "stripped" if plan.kind == "video"
                      else "", "draft_of": plan.draft["id"] if plan.draft else ""}
        tags = ["generated", plan.model, plan.quality, plan.aspect]
        return self.library.import_file(path, "image" if plan.kind == "image" else "video", name=title, tags=tags,
                                        provenance=provenance, generation=generation)

    def generated(self, library_id: str) -> dict:
        """A generated asset of the library as run()'s result (the window places what its worker made)."""
        try:
            record = self.library.get(library_id)
        except ValueError:
            raise GenerateError("That generated asset is no longer in the asset library.") from None
        info = record.get("generation") or {}
        if (record.get("provenance") or {}).get("license") != LICENCE or not info:
            raise GenerateError("Only a picture or video Cutroom generated can be placed this way.")
        path = self.library.path(record)
        width, height = picture_size(path) if info.get("kind") == "image" else (0, 0)
        return {"library_id": record["id"], "path": str(path), "kind": info.get("kind", "image"),
                "quality": info.get("quality", ""), "model": info.get("model", ""), "usd": info.get("usd", 0.0),
                "estimate": "", "prompt": info.get("prompt", ""), "aspect": info.get("aspect", ""),
                "seconds": int(info.get("seconds") or 0), "width": width, "height": height, "notes": [],
                "draft_of": info.get("draft_of", "")}


def generated_records(library) -> dict:
    """{library id: {"title", "licence"}} of every generated picture and video in the library - the shape of the
    Publishing extension's facts["library_generated"] (publishing._library_generated asks the Asset Hub the same)."""
    found = {}
    for entry in library.search("generated", kinds=["image", "video", "audio"]):
        if entry.get("type") != "asset":
            continue
        record = library.get(entry["id"])
        licence = (record.get("provenance") or {}).get("license", "")
        if licence == LICENCE:
            found[record["id"]] = {"title": record.get("name", ""), "licence": licence}
    return found


def fixture_generator(data_dir, project_id: str, *, service=None, budget_usd: float = 1.00, mode: str = "paid",
                      key: str = "AIzaFixtureKeyNotReal000000000000000000") -> Generator:
    """A Generator on a temporary data folder for tests and media.generate's example: a key in memory (never the
    owner's), the video set to ``mode`` with ``budget_usd``, FakeService in place of Gemini (no network)."""
    settings = ai_providers.AISettings(data_dir, secrets=MemorySecrets({PROVIDER: key} if key else {}))
    service = service or FakeService()
    generator = Generator(data_dir, settings=settings, service_factory=lambda _key: service)
    if mode:
        generator.ledger.set_mode(project_id, mode, budget_usd, name="fixture")
    generator.service = service
    return generator


# ----------------------------------------------------------------------------- the command (Editor method)
def _source_for(result: dict, project):
    from project import Source, new_id
    path = str(Path(result["path"]).resolve(strict=False))
    name = f"Generated: {result.get('prompt', '')}"[:120] or "Generated"
    if result["kind"] == "image":
        width, height = int(result.get("width") or 0), int(result.get("height") or 0)
        return Source(new_id(), path, name, "Image", 5000, True, False, width or project.width,
                      height or project.height, 0.0)
    try:
        from media_engine import probe_media
        probed = probe_media(path)
        probed.id, probed.name, probed.path = new_id(), name, path
        return probed
    except Exception:  # noqa: BLE001 - the request's own facts when the file cannot be probed here
        width, height = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (720, 720)}.get(result.get("aspect"),
                                                                                         (1280, 720))
        return Source(new_id(), path, name, "Video", int(result.get("seconds") or DEFAULT_SECONDS) * 1000, True,
                      False, width, height, 24.0)


def generate_media(self, prompt: str = "", kind: str = "image", quality: str = "draft", aspect: str = "16:9",
                   seconds: int = DEFAULT_SECONDS, at_ms: int = -1, place: bool = True, draft_id: str = "",
                   library_id: str = "") -> dict:
    """Generate a B-roll picture (or a short video) with the owner's Gemini key and put it in the project in ONE
    undo: a Media Bin item and, unless ``place`` is false, a clip at ``at_ms`` (-1: the start) on a free video
    track, sound off, never over a protected range. ``draft_id``: make that draft final and switch its clips to the
    final. ``library_id``: place a picture this command already made (the window generates on a worker)."""
    generator = getattr(self, "generator", None)
    if generator is None:
        raise ValueError("Generation runs from Picture and Motion > Generate B-roll Picture... (it needs the "
                         "window's data folder and your Gemini key).")
    if type(at_ms) is not int or at_ms < -1:
        raise ValueError("at_ms is a time in whole milliseconds, or -1 for the start.")
    if place and not draft_id and not library_id:
        from broll import protected_spans
        start = max(0, at_ms)
        end = start + (5000 if kind == "image" else int(seconds) * 1000)
        if any(first < end and start < last for first, last in protected_spans(self.project)):
            # Said BEFORE anything is sent, so nothing is paid for a shot that could not be placed.
            raise ValueError("The generated shot would cover a protected part (recitation or a quotation) at that "
                             "time; it is never covered. Choose another time. Nothing was sent.")
    try:
        if library_id:
            result = generator.generated(library_id)
        else:
            result = generator.run(self.project.id, prompt, kind=kind, quality=quality, aspect=aspect,
                                   seconds=seconds, draft_id=draft_id)
    except GenerateError as error:
        raise ValueError(str(error)) from None
    source = _source_for(result, self.project)
    draft_path = ""
    if result.get("draft_of"):
        try:
            draft_path = str(generator.library.path(result["draft_of"]))
        except ValueError:
            draft_path = ""

    def change(project) -> dict:
        from broll import protected_spans
        from project import Clip, Track, new_id, normalized_path
        key = normalized_path(source.path)
        existing = next((item for item in project.sources if item.path and normalized_path(item.path) == key), None)
        placed = existing or source
        if existing is None:
            project.sources.append(source)
        switched = []
        if draft_path:
            drafted = normalized_path(draft_path)
            old = {item.id for item in project.sources if item.path and normalized_path(item.path) == drafted}
            for clip in project.clips:
                if clip.source_id in old:
                    clip.source_id = placed.id
                    if placed.media_type != "Image":
                        clip.in_ms = 0
                        clip.duration_ms = min(clip.duration_ms, max(1, placed.duration_ms))
                    switched.append(clip.id)
        clip_id = ""
        if place and not switched:
            start = max(0, at_ms)
            duration = 5000 if placed.media_type == "Image" else max(1, int(placed.duration_ms))
            end = start + duration
            for first, last in protected_spans(project):
                if first < end and start < last:
                    raise ValueError("The generated shot would cover a protected part (recitation or a quotation) "
                                     "at that time; it is never covered. Choose another time.")
            track = None
            for item in project.tracks:
                if item.kind == "Video" and not item.locked and not any(
                        clip.track_id == item.id and clip.start_ms < end and clip.end_ms > start
                        for clip in project.clips):
                    track = item
                    break
            if track is None:
                videos = [index for index, item in enumerate(project.tracks) if item.kind == "Video"]
                track = Track(new_id(), TRACK_NAME, "Video")
                project.tracks.insert((videos[-1] + 1) if videos else 0, track)
            clip = Clip(new_id(), placed.id, track.id, start, 0, duration)
            clip.sound = False  # A generated video's own sound (it can hold music) is never used.
            clip.label = f"Generated: {result.get('prompt', '')}"[:80]
            project.clips.append(clip)
            clip_id = clip.id
        return {"source_id": placed.id, "clip_id": clip_id, "switched": switched}

    placed = self._change(change)
    return {**placed, "library_id": result["library_id"], "kind": result["kind"], "quality": result["quality"],
            "model": result["model"], "usd": result["usd"], "notes": list(result.get("notes") or [])}


METHODS = {"generate_media": generate_media}


def attach(editor_class) -> None:
    """Give the Editor the media.generate command and its ``generator`` (None until the window or a fixture sets
    one)."""
    if "generator" not in editor_class.__dict__:
        editor_class.generator = None
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["ASPECTS", "DEFAULT_SECONDS", "FakeService", "GeminiService", "GenerateError", "Generator", "KINDS",
           "LICENCE", "MemorySecrets", "Plan", "QUALITIES", "QUALITY_UNITS", "REQUEST_SHAPES", "ResultCheck",
           "SECONDS", "TRACK_NAME", "attach", "default_model", "fixture_generator", "fixture_png",
           "generate_media", "generated_records", "picture_size", "video_available"]
