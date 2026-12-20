"""The Video Map (owner's requests 102-103, research r6 / r10 of 15 November 2026): ONE cached understanding pass
over a video, and a short description of it with an ID on everything a planner may choose.

    load_models(data_dir)          the optional models on this PC whose SHA-256 matches the one recorded here
    build(path, store=, ...)       the pass (cached) plus the moments for an instruction -> a VideoMap (plain data)
    text_view(vmap)                the short text for a small model (about 600-900 tokens for 2 minutes)
    text_chunks(vmap, max_tokens)  the same cut into time chunks for a long talk (the header in every chunk)
    download_model(data_dir, key, agreed=True)   TransNetV2 / HSEmotion, pinned by URL and SHA-256

The pass, each step timed in vmap["timings"] (seconds):
  shots      TransNetV2 (MIT; finds cuts AND dissolves) on the graphics card when onnx_runtime allows it; on the
             CPU FFmpeg's scene score (VisionStore.shots) - TransNetV2 runs 45 fps there against 949 on DirectML.
             Cuts that would leave a shot shorter than MIN_SHOT_MS are dropped.
             The same single FFmpeg decode files a 360 px sample every SAMPLE_MS into the store's frame cache.
  keyframes  one per shot (its middle) and one every KEYFRAME_MS in a long shot, moved to the nearest sample
  faces      YuNet (VisionStore.face_poses, cached); the main face's expression by HSEmotion (Apache-2.0)
  pictures   SigLIP 2 (semantic_index's model) on each shot's middle keyframe: tags from TAG_WORDS, how new a shot
             looks after the one before ("novelty"), and later the likeness to the owner's instruction
  text       lines of text burned into the picture (burned_text, no model)
  free       a 3 x 3 grid per keyframe: faces (grown down for the body), the person mask (when its model is
             here), text boxes and busy edges fill cells; the empty cells give named free areas
  voice      loudness (the speech map), pitch range (an autocorrelation pitch track, 16 kHz) per second
  seeing     one short line per shot from the seeing model (vision_models.describe_shots(lines=True): numbered
             4 x 4 sheets), only with a provider the caller got from vision_models.vision_provider (Local / Paid /
             Mixed and the frames notice are decided there; a used-up budget raises BudgetStop - never skipped
             silently). An Ollama model is loaded in the background at the start (vision_models.keep_loaded).
  moments    a score per window: 0.30 likeness to the instruction, 0.25 voice energy, 0.15 expression change,
             0.15 shot novelty, 0.15 key sentences (a missing signal is left out and the others re-weighted); the
             best windows at least MOMENT_GAP_MS apart. Protected parts (recitation) are marked and never a moment.

What depends only on the media (everything up to "voice") is cached in <cache_dir>/<key>.json, the key being the
media's content key (vision.content_key) with the settings and the models used. ``cache_dir`` is the caller's
(the window: <data>/cache/video_map; tests: a temporary folder); None keeps nothing. The words, the instruction,
the key sentences and the moments are worked out at every build (milliseconds). Shot descriptions are kept by the
VisionStore (scenes/<key>.json), so a shot is described once.

Nothing here needs a model: without TransNetV2, HSEmotion, SigLIP or a seeing model the map is still made from
FFmpeg and the detectors, and vmap["notes"] says in plain words what was left out.
"""

from __future__ import annotations

import logging
import base64
import bisect
from dataclasses import dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import threading
import time
import uuid

import media_engine as engine
import proc_guard

MAP_VERSION = 1
MIN_SHOT_MS = 500            # A cut that would leave a shot shorter than this is dropped (TransNetV2's padding
#                              made a 0.17 s artefact on the test video).
KEYFRAME_MS = 5000           # A long shot gets a keyframe about every 5 s.
SAMPLE_MS = 500              # The decode files a 360 px sample this often (keyframes snap to them).
TRANSNET_THRESHOLD = 0.5     # TransNetV2's output is already a probability.
TRANSNET_SIZE = (48, 27)     # Its input: 100 frames of 48 x 27 RGB, 0..255 floats.
TRANSNET_WINDOW, TRANSNET_STEP, TRANSNET_PAD = 100, 50, 25
EMOTION_SIZE = 224
EMOTION_BATCH = 8
EMOTION_MEAN = (0.485, 0.456, 0.406)
EMOTION_STD = (0.229, 0.224, 0.225)
EMOTION_LABELS = ("angry", "scornful", "disgusted", "afraid", "smiling", "calm", "sad", "surprised")
MIN_FACE_PX = 24             # A smaller face (at the 360 px keyframe) gets no expression.
GRID = 3
CELL_FULL = 0.2              # A cell this covered by a face, person or text is not free.
EDGE_BUSY = 1.6              # A cell whose edges are this much above the picture's median cell is busy ...
EDGE_MIN = 10.0              # ... and at least this strong (mean Sobel magnitude, 0..255).
REGIONS = (("top", (0, 1, 2)), ("bottom", (6, 7, 8)), ("left", (0, 3, 6)), ("right", (2, 5, 8)),
           ("top-left", (0,)), ("top-right", (2,)), ("bottom-left", (6,)), ("bottom-right", (8,)), ("centre", (4,)))
AUDIO_RATE = 16000
PITCH_HOP = 320              # 20 ms
PITCH_WINDOW = 1024
PITCH_LAGS = (AUDIO_RATE // 400, AUDIO_RATE // 80)
PITCH_VOICED = 0.45          # A normalised autocorrelation peak this strong: a voiced frame.
WINDOW_MS = 4000             # A moment window ...
STEP_MS = 1000               # ... every second.
MOMENT_GAP_MS = 8000         # Moments start at least this far apart.
MIN_MOMENT_SCORE = 0.05      # A window scoring under this is no moment (nothing stands out there).
LOCAL_SEEING = ("ollama", "local", "lmstudio", "openai_compatible")  # Seeing models that may share the card.
WEIGHTS = {"instruction": 0.30, "energy": 0.25, "expression": 0.15, "novelty": 0.15, "key": 0.15}
SIGNAL_WORDS = {"instruction": "close to the instruction", "energy": "strong voice", "expression":
                "expression changes", "novelty": "new picture", "key": "key sentence"}
TAG_WORDS = (
    "person", "man", "woman", "child", "family", "crowd", "face", "hands", "mosque", "dome", "minaret", "kaaba",
    "prayer", "quran", "book", "calligraphy", "desk", "microphone", "studio", "classroom", "stage", "screen",
    "laptop", "phone", "office", "kitchen", "food", "table", "room", "house", "garden", "flower", "tree", "forest",
    "mountain", "desert", "sea", "river", "waterfall", "rain", "snow", "sky", "clouds", "sunset", "night", "stars",
    "moon", "sun", "city", "street", "road", "car", "bus", "train", "airplane", "building", "market", "shop",
    "hospital", "school", "animal", "bird", "horse", "camel", "cat", "space", "rocket", "planet", "earth", "map",
    "chart", "text", "money", "clock", "light", "fire", "candle", "wedding", "celebration", "sport", "ball")
TAG_PROMPT = "a photo of {}"
TAG_MARGIN = 0.015           # A tag must stand this far above the tenth-best word ...
TAG_COUNT = 3                # ... and at most this many per shot.
TEXT_TOKENS = 900            # text_view's budget (ai_budget.count_tokens) for one chunk.
TEXT_SEGMENTS = 10           # Segments shown besides the key ones and the moments' own.

MODEL_ROOT = ("models", "video_map")
# Recorded 15 November 2026 from the pinned files (the SHA-256 each host publishes matched the downloaded file).
MODELS = {
    "transnetv2": {
        "title": "TransNetV2 shot detection (ONNX export)", "licence": "MIT", "size_mb": 31,
        "source": "huggingface.co/elya5/transnetv2 revision e1cfcb71 (github.com/soCzech/TransNetV2)",
        "url": "https://huggingface.co/elya5/transnetv2/resolve/e1cfcb717af91e41ffb84b5fd851505682c576ee/"
               "transnetv2.onnx",
        "file": "transnetv2.onnx", "size": 31_250_929,
        "sha256": "c4d54a682bace32f25136ef83ca2c9d403e8f8193775efeb995172a0d95a8e0c",
    },
    "hsemotion": {
        "title": "HSEmotion face expressions (EfficientNet-B0, 8 expressions)", "licence": "Apache-2.0",
        "size_mb": 16,
        "source": "github.com/HSE-asavchenko/face-emotion-recognition commit 520a051c (models/affectnet_emotions)",
        "url": "https://github.com/HSE-asavchenko/face-emotion-recognition/raw/"
               "520a051c64cd191521e5934655314e769a319684/models/affectnet_emotions/onnx/enet_b0_8_best_afew.onnx",
        "file": "enet_b0_8_best_afew.onnx", "size": 16_039_595,
        "sha256": "7aa2ea31c1311f4f8aa9d3fdb085d418dd4e7a48c4b9ed41df8c044f91d0213f",
    },
}

CACHE_DIR = None             # The window sets <data>/cache/video_map (configure); None keeps nothing on disk.
DATA_DIR = None              # The data folder of the models.
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_TAG_VECTORS: dict = {}      # (embedder key, words) -> text vectors, once per run
_TAG_LOCK = threading.Lock()


class VideoMapError(RuntimeError):
    """A plain-words problem with the Video Map."""


class AgreementNeeded(VideoMapError):
    """The model download needs the owner's yes; the message is the question to ask."""


def configure(*, cache_dir=None, data_dir=None) -> None:
    """The window's folders: the map cache and the data folder of the models."""
    global CACHE_DIR, DATA_DIR
    CACHE_DIR = Path(cache_dir) if cache_dir else None
    DATA_DIR = Path(data_dir) if data_dir else None


def _np():
    import numpy
    return numpy


def _check(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise engine.RenderCancelled("Operation cancelled.")


def _hold(store, cancel) -> None:
    wait = getattr(store, "wait_if_paused", None)
    if callable(wait):
        wait(cancel)
    _check(cancel)


def clock(ms) -> str:
    """m:ss (h:mm:ss from an hour)."""
    seconds = max(0, int(ms)) // 1000
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


# ----------------------------------------------------------------------------- the models on disk
def model_path(data_dir, key: str) -> Path:
    return Path(data_dir).joinpath(*MODEL_ROOT) / MODELS[key]["file"]


def agreement_text(key: str) -> str:
    entry = MODELS[key]
    return (f"The Video Map can use {entry['title']}: about {entry['size_mb']} MB from {entry['source']}, licence "
            f"{entry['licence']}. It is checked against its recorded SHA-256 before it is used and runs on this PC "
            "only; nothing is sent anywhere. Download it now?")


def model_status(data_dir, key: str) -> tuple[Path | None, str]:
    """(the model file when it may be used, else None; why not, in plain words)."""
    from checksums import file_sha256
    if data_dir is None:
        return None, "No data folder is set."
    path = model_path(data_dir, key)
    if not path.is_file():
        return None, f"{MODELS[key]['title']} is not on this PC."
    if path.stat().st_size != MODELS[key]["size"] or file_sha256(path) != MODELS[key]["sha256"]:
        return None, f"{MODELS[key]['file']} does not match its recorded checksum, so it is not used."
    return path, ""


def download_model(data_dir, key: str, *, agreed: bool = False, fetch=None, progress=None,
                   cancel_event=None) -> Path:
    """Fetch a model into <data>/models/video_map - only with the owner's agreement. ``fetch(url, target, size,
    sha256, progress=, cancel_event=)`` is ai_local.download when not given; the file is checked again here."""
    from checksums import file_sha256
    if key not in MODELS:
        raise VideoMapError("Unknown Video Map model.")
    if agreed is not True:
        raise AgreementNeeded(agreement_text(key))
    if fetch is None:
        from ai_local import download as fetch
    entry = MODELS[key]
    target = model_path(data_dir, key)
    target.parent.mkdir(parents=True, exist_ok=True)
    fetch(entry["url"], target, entry["size"], entry["sha256"], progress=progress, cancel_event=cancel_event)
    if not target.is_file() or file_sha256(target) != entry["sha256"]:
        target.unlink(missing_ok=True)
        raise VideoMapError(f"{entry['file']} did not match its recorded checksum, so it was removed.")
    return target


@dataclass
class Models:
    """The optional models of the pass (any may be None). ``shots``: a TransNetV2 session (run(None, {"input":
    ...})); ``shots_gpu``: whether it runs on the graphics card (only then does "auto" use it); ``emotion``: an
    HSEmotion session; ``embedder``: semantic_index's picture model (images(paths), texts(texts), supports_text,
    key, floor); ``person``: the person-mask model file, or a segmenter factory for tests. ``data_dir``: where
    load_models found them (ensure() loads them again after release_card())."""
    shots: object = None
    shots_gpu: bool = False
    emotion: object = None
    embedder: object = None
    person: object = None
    data_dir: object = None
    _released: dict | None = None

    def names(self) -> dict:
        """What the cache key records of the models in use (the same after release_card)."""
        if self._released is not None:
            return dict(self._released)
        return {"shots": bool(self.shots), "shots_gpu": bool(self.shots_gpu), "emotion": bool(self.emotion),
                "embedder": str(getattr(self.embedder, "key", "") or ("yes" if self.embedder else "")),
                "person": bool(self.person)}

    def on_card(self) -> bool:
        """Whether any session here runs on the graphics card."""
        def card(session):
            try:
                return any(name != "CPUExecutionProvider" for name in session.get_providers())
            except Exception:  # noqa: BLE001 - not a session
                return False
        return bool(self.shots_gpu or (self.emotion is not None and card(self.emotion))
                    or (self.embedder is not None and card(getattr(self.embedder, "vision", None))))

    def release_card(self) -> bool:
        """Let go of the sessions on the graphics card before a seeing model on this PC runs there: measured on the
        RTX 2060 (6 GB), qwen3.5:4b's 16-tile request took 24-68 s with them open and 5-7 s without. True when
        something was released; ensure() loads them again (from ``data_dir``) when the next pass needs them."""
        if self._released is not None or not self.on_card():
            return False
        self._released = self.names()
        self.shots = self.emotion = None
        if self.embedder is not None and hasattr(self.embedder, "vision"):
            self.embedder.vision = None  # Its text half (on the CPU) still matches the instruction.
        import gc
        gc.collect()
        return True

    def ensure(self) -> None:
        """The models again after release_card (nothing to do otherwise, or without ``data_dir``)."""
        if self._released is None:
            return
        wanted = self._released
        self._released = None
        if self.data_dir is None:
            return
        fresh = load_models(self.data_dir, embedder="auto" if wanted.get("embedder") else None)
        self.shots, self.shots_gpu, self.emotion = fresh.shots, fresh.shots_gpu, fresh.emotion
        self.embedder = fresh.embedder


def load_models(data_dir=None, *, embedder="auto") -> Models:
    """The models on this PC that match their recorded SHA-256, each on the graphics card where onnx_runtime allows
    it (GPU_MODELS); any that is missing or fails to open is None. ``embedder``: "auto" (semantic_index's SigLIP),
    None, or an embedder object."""
    data_dir = data_dir if data_dir is not None else DATA_DIR
    models = Models(data_dir=data_dir)
    if data_dir is None:
        return models
    import onnx_runtime
    if onnx_runtime.available():
        path, _why = model_status(data_dir, "transnetv2")
        if path is not None:
            try:
                models.shots = onnx_runtime.session(path)
                models.shots_gpu = any(name != onnx_runtime.CPU_PROVIDER for name in models.shots.get_providers())
            except Exception:  # noqa: BLE001 - a damaged file: FFmpeg's scene score
                models.shots = None
        path, _why = model_status(data_dir, "hsemotion")
        if path is not None:
            try:
                models.emotion = onnx_runtime.session(path)
            except Exception:  # noqa: BLE001 - no expressions
                models.emotion = None
    if embedder == "auto":
        try:
            import semantic_index
            models.embedder = semantic_index.load_embedder(data_dir)
        except Exception:  # noqa: BLE001 - no picture model: no tags, novelty by colour
            models.embedder = None
    else:
        models.embedder = embedder
    try:
        import subject_isolation
        models.person = subject_isolation.model_available(data_dir)
    except Exception:  # noqa: BLE001 - no person mask: faces stand for the person
        models.person = None
    return models


# ----------------------------------------------------------------------------- shots
def transnet_probabilities(frames, session, *, cancel=None) -> list[float]:
    """TransNetV2's transition probability for every frame of ``frames`` (an iterable of uint8 arrays of shape
    (n, 27, 48, 3), any n - the decoder's chunks): windows of 100 frames every 50, the first padded with 25 copies
    of the first frame and the last with the last frame; frames 25..74 of each window are kept (the model's own
    way)."""
    np = _np()
    name = session.get_inputs()[0].name
    buffer = None
    out: list[float] = []
    total = 0
    last = None

    def run(window):
        result = session.run(None, {name: window[None].astype(np.float32)})[0]
        return np.asarray(result, dtype=np.float32).reshape(-1)[TRANSNET_PAD:TRANSNET_PAD + TRANSNET_STEP]

    for chunk in frames:
        chunk = np.asarray(chunk, dtype=np.uint8)
        if not len(chunk):
            continue
        if buffer is None:
            buffer = np.repeat(chunk[:1], TRANSNET_PAD, axis=0)
        buffer = np.concatenate([buffer, chunk])
        total += len(chunk)
        last = chunk[-1:]
        while len(buffer) >= TRANSNET_WINDOW:
            _check(cancel)
            out.extend(float(value) for value in run(buffer[:TRANSNET_WINDOW]))
            buffer = buffer[TRANSNET_STEP:]
    if buffer is None:
        return []
    while len(out) < total:
        _check(cancel)
        if len(buffer) < TRANSNET_WINDOW:
            buffer = np.concatenate([buffer, np.repeat(last, TRANSNET_WINDOW - len(buffer), axis=0)])
        out.extend(float(value) for value in run(buffer[:TRANSNET_WINDOW]))
        buffer = buffer[TRANSNET_STEP:]
    return out[:total]


def cuts_from_probabilities(probabilities, duration_ms: int, *, threshold: float = TRANSNET_THRESHOLD) -> list[int]:
    """Cut times (ms) from per-frame transition probabilities: each run of frames above ``threshold`` is one cut;
    a one-frame run marks the old shot's last frame (TransNetV2's scenes end there), so the cut is the next frame; a
    longer run (a dissolve) cuts in its middle. Frame k is at k * duration / frames."""
    count = len(probabilities)
    if not count:
        return []
    cuts = []
    index = 0
    while index < count:
        if probabilities[index] > threshold:
            first = index
            while index + 1 < count and probabilities[index + 1] > threshold:
                index += 1
            frame = (first + index + 2) // 2
            if 0 < frame < count:
                cuts.append(round(frame * duration_ms / count))
        index += 1
    return cuts


def clean_cuts(cuts, duration_ms: int, min_shot_ms: int = MIN_SHOT_MS) -> list[int]:
    """The cuts in order, without those that would leave a shot (or the last one) shorter than ``min_shot_ms``."""
    kept: list[int] = []
    for cut in sorted({int(cut) for cut in cuts}):
        if cut - (kept[-1] if kept else 0) < min_shot_ms:
            continue
        if duration_ms and duration_ms - cut < min_shot_ms:
            continue
        kept.append(cut)
    return kept


class _Decode:
    """ONE FFmpeg run over the whole video (research r10: share one decode): the samples - a 360 px JPEG every
    SAMPLE_MS - go straight into the VisionStore's frame cache (frames/<key>/<ms>.jpg, so store.frames and the face
    finder read them without seeking), and at the same time either every frame at 48 x 27 RGB for TransNetV2
    (``frames()``, read from the pipe) or FFmpeg's scene score (``scene_cuts()``)."""

    def __init__(self, path, store, info: dict, *, transnet: bool, cancel=None):
        import planner
        self.path, self.store, self.info, self.cancel = Path(path), store, info, cancel
        self.transnet = transnet
        ffmpeg, _ffprobe = engine.discover_tools()
        self.folder = Path(store.frame_folder(path))
        self.folder.mkdir(parents=True, exist_ok=True)
        self.temporary = self.folder / f".decode-{uuid.uuid4().hex[:10]}"
        self.temporary.mkdir()
        height = max(2, min(360, int(info.get("height") or 360)) // 2 * 2)
        rate = 1000 / SAMPLE_MS
        width, small = TRANSNET_SIZE
        if transnet:
            graph = (f"[0:v]split=2[a][b];[a]scale={width}:{small}[t];[b]fps={rate:g}:round=near,"
                     f"scale=-2:{height}[k]")
            first = ["-map", "[t]", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        else:
            threshold = (planner.scene_changes.__kwdefaults__ or {}).get("threshold", 0.29)
            # The first frame always passes (task BRAIN, 15 Nov): a video with no cut sent no frame to the null output,
            # FFmpeg 9 then ended with an error ("Could not open encoder before EOF") and the whole map was lost. The
            # cut at 0 is dropped by scene_cuts.
            graph = (f"[0:v]split=2[a][b];[a]select='eq(n,0)+gt(scene,{threshold:g})',metadata=print:file=-[t];"
                     f"[b]fps={rate:g}:round=near,scale=-2:{height}[k]")
            first = ["-map", "[t]", "-f", "null", "-"]
        arguments = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-filter_complex",
                     graph, *first, "-map", "[k]", "-q:v", "3", "-start_number", "0",
                     str(self.temporary / "%06d.jpg")]
        options = {"creationflags": _NO_WINDOW} if os.name == "nt" else {}
        self.process = proc_guard.popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, **options)

    def frames(self, chunk: int = TRANSNET_WINDOW):
        """Every frame at 48 x 27 RGB, ``chunk`` frames at a time (a paused window holds the reading; FFmpeg then
        waits on the full pipe)."""
        np = _np()
        width, height = TRANSNET_SIZE
        size = width * height * 3
        while True:
            _hold(self.store, self.cancel)
            data = self.process.stdout.read(size * chunk)
            if not data:
                break
            whole = len(data) // size * size
            if whole:
                yield np.frombuffer(data[:whole], dtype=np.uint8).reshape(-1, height, width, 3)

    def scene_cuts(self) -> list[int]:
        import planner
        output = b""
        while True:
            _hold(self.store, self.cancel)
            data = self.process.stdout.read(1 << 16)
            if not data:
                break
            output += data
        text = output.decode("utf-8", "replace")
        return sorted({round(float(value) * 1000) for value in planner._SCENE_CUT.findall(text)} - {0})

    def finish(self) -> int:
        """Wait for FFmpeg, then file the samples into the frame cache; the number of samples."""
        try:
            self.process.wait(timeout=600)
            if self.process.returncode:
                raise engine.MediaError(f"The frames of {self.path.name} could not be read for the Video Map.")
            count = 0
            for file in sorted(self.temporary.glob("*.jpg")):
                target = self.folder / f"{int(file.stem) * SAMPLE_MS}.jpg"
                if file.stat().st_size and not target.is_file():
                    os.replace(file, target)
                count += 1
            return count
        finally:
            self.close()

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=5)
        if self.process.stdout is not None:
            self.process.stdout.close()
        import shutil
        shutil.rmtree(self.temporary, ignore_errors=True)


def detect_shots(path, store, models: Models, info: dict, *, method: str = "auto", cancel=None) -> tuple[list, str]:
    """(cut times in ms, the method used): "transnet" when asked, or with "auto" when TransNetV2 runs on the
    graphics card; otherwise "ffmpeg" (FFmpeg's scene score, VisionStore.shots' filter). Either way the same FFmpeg
    run files a 360 px sample every SAMPLE_MS into the store's frame cache. Cuts leaving a shot under MIN_SHOT_MS
    are dropped."""
    duration = int(info.get("duration_ms") or 0)
    if info.get("still") or not info.get("video"):
        return [], "still"
    use_transnet = models.shots is not None and (method == "transnet" or (method == "auto" and models.shots_gpu))
    decode = _Decode(path, store, info, transnet=use_transnet, cancel=cancel)
    try:
        if use_transnet:
            probabilities = transnet_probabilities(decode.frames(), models.shots, cancel=cancel)
            cuts = cuts_from_probabilities(probabilities, duration)
        else:
            cuts = decode.scene_cuts()
        decode.finish()
    finally:
        decode.close()
    return clean_cuts(cuts, duration), "transnet" if use_transnet else "ffmpeg"


def snap(ms: int, start: int, end: int) -> int:
    """``ms`` moved to the nearest sample time (a multiple of SAMPLE_MS) inside start..end, when there is one."""
    near = round(ms / SAMPLE_MS) * SAMPLE_MS
    for candidate in (near, near - SAMPLE_MS, near + SAMPLE_MS):
        if start <= candidate < end:
            return candidate
    return ms


def keyframe_times(start: int, end: int, step: int = KEYFRAME_MS) -> list[int]:
    """A shot's keyframes: its middle for a short shot; one in the middle of each of ceil(length / step) equal
    parts for a long one (about one every 5 s)."""
    length = max(1, end - start)
    parts = max(1, math.ceil(length / step))
    return [start + round((index + 0.5) * length / parts) for index in range(parts)]


# ----------------------------------------------------------------------------- one keyframe
def _picture(path):
    import cv2
    np = _np()
    try:
        data = np.fromfile(str(path), dtype=np.uint8)
    except OSError:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None


def _softmax(values):
    np = _np()
    values = np.asarray(values, dtype=np.float64)
    values = np.exp(values - values.max(axis=-1, keepdims=True))
    return values / values.sum(axis=-1, keepdims=True)


def valence(probabilities) -> float:
    """-1..1 from the 8 expression probabilities: smiling (and a little surprise) up, the unpleasant ones down."""
    p = list(probabilities)
    return round(max(-1.0, min(1.0, p[4] + 0.3 * p[7] - (p[0] + p[1] + p[2] + p[3] + p[6]))), 3)


def expressions(session, crops) -> list[dict]:
    """[{"label", "valence", "score"}] for RGB face crops (HSEmotion: 224 px, ImageNet mean / spread)."""
    import cv2
    np = _np()
    if not crops:
        return []
    name = session.get_inputs()[0].name
    rows = []
    for crop in crops:
        picture = cv2.resize(crop, (EMOTION_SIZE, EMOTION_SIZE), interpolation=cv2.INTER_AREA).astype(np.float32)
        picture = (picture / 255.0 - np.array(EMOTION_MEAN, np.float32)) / np.array(EMOTION_STD, np.float32)
        rows.append(picture.transpose(2, 0, 1))
    found = []
    for first in range(0, len(rows), EMOTION_BATCH):
        batch = rows[first:first + EMOTION_BATCH]
        # Always EMOTION_BATCH faces (the last batch padded): DirectML prepares the graph once per input shape.
        padded = batch + [batch[-1]] * (EMOTION_BATCH - len(batch))
        logits = session.run(None, {name: np.stack(padded).astype(np.float32)})[0][:len(batch)]
        for probabilities in _softmax(logits):
            best = int(np.argmax(probabilities))
            found.append({"label": EMOTION_LABELS[best], "valence": valence(probabilities),
                          "score": round(float(probabilities[best]), 3)})
    return found


def _cover(box, width: int, height: int) -> list[float]:
    """The share of each grid cell (row by row) a box (x, y, w, h in pixels) covers."""
    x, y, w, h = box
    shares = []
    for row in range(GRID):
        for column in range(GRID):
            left, top = column * width / GRID, row * height / GRID
            right, bottom = left + width / GRID, top + height / GRID
            across = max(0.0, min(right, x + w) - max(left, x))
            down = max(0.0, min(bottom, y + h) - max(top, y))
            shares.append(across * down / ((width / GRID) * (height / GRID)))
    return shares


def free_cells(picture, faces=(), text=(), person=None) -> tuple[list[float], list[bool]]:
    """(how full each of the 3 x 3 cells is, 0..1; whether its edges are busy) of a BGR picture: faces (x, y, w, h
    in the picture's pixels) grown for the head and the body below, text boxes, the person mask (0..255) and the
    Sobel edges."""
    import cv2
    np = _np()
    height, width = picture.shape[:2]
    full = [0.0] * (GRID * GRID)
    for x, y, w, h in faces:
        grown = (x - 0.25 * w, y - 0.25 * h, 1.5 * w, h * 3.5)  # the hair above, the body below
        full = [max(a, b) for a, b in zip(full, _cover(grown, width, height))]
    for x, y, w, h in text:
        grown = (x - 0.05 * w, y - 0.2 * h, 1.1 * w, 1.4 * h)
        full = [max(a, b) for a, b in zip(full, _cover(grown, width, height))]
    if person is not None:
        mask = np.asarray(person) >= 128
        for row in range(GRID):
            for column in range(GRID):
                part = mask[row * height // GRID:(row + 1) * height // GRID,
                            column * width // GRID:(column + 1) * width // GRID]
                if part.size:
                    index = row * GRID + column
                    full[index] = max(full[index], float(part.mean()))
    gray = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY) if picture.ndim == 3 else picture
    gray = gray.astype(np.float32)
    magnitude = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    energy = [float(magnitude[row * height // GRID:(row + 1) * height // GRID,
                              column * width // GRID:(column + 1) * width // GRID].mean())
              for row in range(GRID) for column in range(GRID)]
    middle = float(np.median(energy)) or 1e-6
    busy = [value >= EDGE_MIN and value >= EDGE_BUSY * middle for value in energy]
    return [round(min(1.0, value), 3) for value in full], busy


def free_regions(full, busy) -> list[str]:
    """The named areas (REGIONS) whose cells are all free, bands first; a corner inside a free band is not repeated;
    at most three."""
    free = [value < CELL_FULL and not edge for value, edge in zip(full, busy)]
    named: list[str] = []
    taken: set = set()
    for name, cells in REGIONS:
        if all(free[cell] for cell in cells) and not set(cells) <= taken:
            named.append(name)
            taken |= set(cells)
    return named[:3]


def _main_face(rows, scale_x: float, scale_y: float):
    """The largest face of YuNet's rows (file pixels) in keyframe pixels: (x, y, w, h)."""
    best = None
    for row in rows or []:
        x, y, w, h = (float(value) for value in row[:4])
        box = (x * scale_x, y * scale_y, w * scale_x, h * scale_y)
        if best is None or box[2] * box[3] > best[2] * best[3]:
            best = box
    return best


def _person_mask(models: Models, picture):
    """The person mask of a keyframe (0..255), None without the model or with no person."""
    if not models.person:
        return None
    try:
        import subject_isolation
        if callable(models.person):
            return subject_isolation.segment_image(picture, segmenter_factory=models.person, refine=False)
        return subject_isolation.segment_image(picture, model=models.person, refine=False)
    except Exception as quiet_error:  # noqa: BLE001 - no person found, a model that failed: faces stand for the person
        logging.getLogger("cutroom").info(
            'No person mask for a sample; the faces stand for the person: %s', quiet_error)
        return None


# ----------------------------------------------------------------------------- the voice
def _audio(path, cancel):
    """The sound as 16 kHz mono float32 (None without sound)."""
    np = _np()
    ffmpeg, _ffprobe = engine.discover_tools()
    _check(cancel)
    options = {"creationflags": _NO_WINDOW} if os.name == "nt" else {}
    done = proc_guard.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-map",
                           "0:a:0", "-ac", "1", "-ar", str(AUDIO_RATE), "-f", "s16le", "-"],
                          stdin=subprocess.DEVNULL, capture_output=True, timeout=3600, **options)
    if done.returncode or not done.stdout:
        return None
    return np.frombuffer(done.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def pitch_track(samples) -> tuple[list[float], list[bool]]:
    """(pitch in semitones above 55 Hz or 0, voiced) per 20 ms frame: the strongest normalised autocorrelation peak
    between 80 and 400 Hz, voiced when it is at least PITCH_VOICED."""
    np = _np()
    samples = np.asarray(samples, dtype=np.float32)
    count = max(0, (len(samples) - PITCH_WINDOW) // PITCH_HOP + 1)
    pitches, voiced = [], []
    low, high = PITCH_LAGS
    window = np.hanning(PITCH_WINDOW).astype(np.float32)
    for first in range(0, count, 1000):
        index = np.arange(first, min(count, first + 1000))[:, None] * PITCH_HOP + np.arange(PITCH_WINDOW)[None, :]
        frames = samples[index]
        frames = (frames - frames.mean(axis=1, keepdims=True)) * window
        spectrum = np.fft.rfft(frames, 2 * PITCH_WINDOW, axis=1)
        correlation = np.fft.irfft(np.abs(spectrum) ** 2, axis=1)[:, :PITCH_WINDOW]
        zero = correlation[:, :1]
        normal = correlation / np.where(zero > 1e-9, zero, 1.0)
        lags = np.argmax(normal[:, low:high], axis=1) + low
        peaks = normal[np.arange(len(lags)), lags]
        loud = zero[:, 0] > 1e-4
        for lag, peak, sounding in zip(lags, peaks, loud):
            yes = bool(sounding and peak >= PITCH_VOICED)
            voiced.append(yes)
            pitches.append(round(12 * math.log2(AUDIO_RATE / lag / 55.0), 2) if yes else 0.0)
    return pitches, voiced


def voice_seconds(path, cancel=None, *, samples=None, speech=None) -> dict:
    """Per second of the sound: "loudness" (dBFS of the speech, or of everything when no speech map), "pitch_range"
    (semitones between the 10th and 90th percentile of the voiced pitch over 2 s around it) and "speech" (the share
    of the second that is speech). ``speech``: a speech_map.SpeechMap (made here when None and it can be)."""
    np = _np()
    if samples is None:
        samples = _audio(path, cancel)
    if samples is None or not len(samples):
        return {}
    if speech is None:
        try:
            import speech_map
            speech = speech_map.get_map(path, cancel)
        except engine.RenderCancelled:
            raise
        except Exception:  # noqa: BLE001 - the pitch track alone
            speech = None
    pitches, voiced = pitch_track(samples)
    frames_per_second = 1000 // 20
    seconds = max(1, math.ceil(len(samples) / AUDIO_RATE))
    rms = np.sqrt(np.add.reduceat(samples ** 2, np.arange(0, len(samples), AUDIO_RATE // frames_per_second))
                  / (AUDIO_RATE // frames_per_second))
    levels = 20 * np.log10(np.maximum(rms, 1e-6))
    if speech is not None:
        import speech_map
        classes = np.asarray(speech.classes)
        talking = classes == speech_map.SPEECH
        levels = np.asarray(speech.levels, dtype=np.float64)
    else:
        talking = np.zeros(len(levels), dtype=bool)
        talking[:len(voiced)] = voiced[:len(talking)]
    loudness, ranges, shares = [], [], []
    for second in range(seconds):
        low, high = second * frames_per_second, (second + 1) * frames_per_second
        part = talking[low:high]
        share = float(part.mean()) if len(part) else 0.0
        level = levels[low:high][part[:len(levels[low:high])]] if share else levels[low:high]
        loudness.append(round(float(np.mean(level)), 1) if len(level) else -90.0)
        near = slice(max(0, low - frames_per_second // 2), high + frames_per_second // 2)  # 2 s around it
        around = [value for value, yes in zip(pitches[near], voiced[near]) if yes]
        ranges.append(round(float(np.percentile(around, 90) - np.percentile(around, 10)), 2) if len(around) >= 5
                      else 0.0)
        shares.append(round(share, 2))
    return {"loudness": loudness, "pitch_range": ranges, "speech": shares}


def _z(values, mask):
    np = _np()
    values = np.asarray(values, dtype=np.float64)
    chosen = values[mask] if mask.any() else values
    spread = float(chosen.std()) if len(chosen) else 0.0
    if spread < 1e-9:
        return None
    return (values - float(chosen.mean())) / spread


def energy_curve(voice: dict, words=(), cues=()) -> list[float]:
    """0..1 per second: the mean of the z-scores (over the speech) of loudness, pitch range and word rate (words a
    second over 2 s, from the word times, else the cues' letters), squashed by a logistic; 0 where nobody speaks."""
    np = _np()
    if not voice:
        return []
    count = len(voice.get("loudness") or [])
    speech = np.asarray(voice.get("speech") or [0.0] * count, dtype=np.float64)[:count]
    mask = speech >= 0.3
    rate = np.zeros(count)
    for start, end, *_rest in words or ():
        middle = (int(start) + int(end)) // 2000
        for second in (middle - 1, middle, middle + 1):
            if 0 <= second < count:
                rate[second] += 1 / 3
    if not words:
        for start, end, text in cues or ():
            length = max(1, (int(end) - int(start)) / 1000)
            per_second = len(str(text)) / 15 / length  # about 15 letters a word with its space
            for second in range(int(start) // 1000, min(count, -(-int(end) // 1000))):
                rate[second] += per_second
    parts = [_z(voice.get("loudness") or [], mask), _z(voice.get("pitch_range") or [0] * count, mask)]
    if words or cues:
        parts.append(_z(rate, mask))
    parts = [part for part in parts if part is not None]
    if not parts:
        return [round(float(value), 3) for value in speech]
    raw = np.mean(parts, axis=0)
    curve = 1 / (1 + np.exp(-raw))
    curve[~mask] *= speech[~mask]
    return [round(float(value), 3) for value in curve]


# ----------------------------------------------------------------------------- the cached pass
def _vectors_text(vectors) -> str:
    np = _np()
    return base64.b64encode(np.asarray(vectors, dtype=np.float16).tobytes()).decode("ascii")


def _vectors_of(text: str, rows: int):
    np = _np()
    if not text or not rows:
        return None
    array = np.frombuffer(base64.b64decode(text), dtype=np.float16).astype(np.float32)
    return array.reshape(rows, -1)


def cache_key(path, settings: dict, models: Models) -> str:
    import vision
    record = json.dumps({"version": MAP_VERSION, "settings": settings, "models": models.names()}, sort_keys=True)
    return hashlib.sha256(f"{vision.content_key(path)}|{record}".encode("utf-8")).hexdigest()[:40]


def _read_cached(cache_dir, key: str):
    if not cache_dir:
        return None
    file = Path(cache_dir) / f"{key}.json"
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("version") == MAP_VERSION else None


def _write_cached(cache_dir, key: str, data: dict) -> None:
    if not cache_dir:
        return
    folder = Path(cache_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        temporary = folder / f".{key}.{uuid.uuid4().hex}.tmp"
        temporary.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
        os.replace(temporary, folder / f"{key}.json")
    except OSError:
        pass  # Made again next time.


def _tag_vectors(embedder, words, cache_dir=None):
    """The text vectors of the tag words: from memory, else <cache_dir>/tags-<hash>.npy, else made (once)."""
    np = _np()
    name = str(getattr(embedder, "key", "") or "")
    key = (name or str(id(embedder)), tuple(words))
    with _TAG_LOCK:
        if key in _TAG_VECTORS:
            return _TAG_VECTORS[key]
    digest = hashlib.sha256(f"{name}|{TAG_PROMPT}|{'|'.join(words)}".encode("utf-8")).hexdigest()[:24]
    file = Path(cache_dir) / f"tags-{digest}.npy" if cache_dir and name else None
    vectors = None
    if file is not None and file.is_file():
        try:
            vectors = np.load(file, allow_pickle=False)
            if len(vectors) != len(words):
                vectors = None
        except (OSError, ValueError):
            vectors = None
    if vectors is None:
        vectors = np.asarray(embedder.texts([TAG_PROMPT.format(word) for word in words]), dtype=np.float32)
        if file is not None:
            try:
                file.parent.mkdir(parents=True, exist_ok=True)
                temporary = file.parent / f".{file.stem}.{uuid.uuid4().hex}.npy"
                np.save(temporary, vectors)
                os.replace(temporary, file)
            except OSError:
                pass
    with _TAG_LOCK:
        _TAG_VECTORS[key] = vectors
    return vectors


def pick_tags(scores, words, *, floor: float = 0.0, count: int = TAG_COUNT) -> list[str]:
    """The best ``count`` words whose score stands TAG_MARGIN above the tenth-best and at least ``floor``."""
    order = sorted(range(len(words)), key=lambda index: -float(scores[index]))
    if not order:
        return []
    tenth = float(scores[order[min(9, len(order) - 1)]])
    return [words[index] for index in order[:count]
            if float(scores[index]) >= max(floor, tenth + TAG_MARGIN)]


def _colour_vector(picture):
    """A small colour histogram (HSV 8 x 4 x 4), normalised: the shot novelty without the picture model."""
    import cv2
    np = _np()
    hsv = cv2.cvtColor(picture, cv2.COLOR_BGR2HSV)
    histogram = cv2.calcHist([hsv], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).reshape(-1)
    norm = float(np.linalg.norm(histogram)) or 1.0
    return histogram / norm


def analyse(path, *, store, models: Models | None = None, settings: dict | None = None, cache_dir=None,
            cancel=None, progress=None, timings: dict | None = None, words=(), cues=()) -> dict:
    """The media-only part of the pass, cached by content key + settings + models: shots, keyframes with faces,
    expressions, text, free areas, picture vectors and tags, and the voice per second. See the module text."""
    np = _np()
    import cv2
    models = models or Models()
    settings = {"shots": "auto", "min_shot_ms": MIN_SHOT_MS, "keyframe_ms": KEYFRAME_MS, **(settings or {})}
    timings = timings if timings is not None else {}
    cache_dir = cache_dir if cache_dir is not None else CACHE_DIR
    started = time.perf_counter()
    method = settings["shots"]
    if method == "auto":
        known = models.names()  # (as they were before a release_card)
        method = "transnet" if known["shots"] and known["shots_gpu"] else "ffmpeg"
    key = cache_key(path, {**settings, "shots": method}, models)
    cached = _read_cached(cache_dir, key)
    if cached is not None:
        timings["cache"] = round(time.perf_counter() - started, 3)
        return cached
    models.ensure()  # Loaded again when an earlier pass let go of the graphics card.

    def step(name, since):
        timings[name] = round(timings.get(name, 0.0) + time.perf_counter() - since, 3)
        return time.perf_counter()

    def report(percent, words_now):
        if progress is not None:
            progress(percent, words_now)

    info = store.info(path, cancel)
    duration = int(info.get("duration_ms") or 0)
    notes = []
    voice_result: dict = {}
    voice_error: list = []

    def voice_job():
        since = time.perf_counter()
        try:
            voice_result.update(voice_seconds(path, cancel))
        except engine.RenderCancelled:
            pass
        except Exception as error:  # noqa: BLE001 - the map without the voice
            voice_error.append(error)
        timings["voice"] = round(time.perf_counter() - since, 3)

    voice_thread = threading.Thread(target=voice_job, name="video-map-voice", daemon=True)
    voice_thread.start()  # The sound in parallel with the pictures (FFmpeg + numpy release the GIL).
    try:
        report(2, "Finding shots")
        now = time.perf_counter()
        cuts, used = detect_shots(path, store, models, info, method=method, cancel=cancel)
        cuts = clean_cuts(cuts, duration, int(settings["min_shot_ms"]))
        now = step("shots", now)
        if used == "ffmpeg" and models.shots is not None:
            notes.append("Shots by FFmpeg's scene score: TransNetV2 runs only on the graphics card (too slow on the "
                         "CPU), so dissolves may be missed.")
        elif used == "ffmpeg":
            notes.append("Shots by FFmpeg's scene score (TransNetV2 is not installed), so dissolves may be missed.")
        edges = [0] + cuts + [duration or 1]
        spans = [(start, end) for start, end in zip(edges, edges[1:]) if end > start] or [(0, max(1, duration))]
        keyframes = []
        for number, (start, end) in enumerate(spans):
            times = [snap(ms, start, end) for ms in keyframe_times(start, end, int(settings["keyframe_ms"]))]
            for ms in dict.fromkeys(times):  # On the decode's samples: read from the cache, no seeking.
                keyframes.append({"ms": int(ms), "shot": number})
        middle_of = {}
        for index, frame in enumerate(keyframes):
            start, end = spans[frame["shot"]]
            best = middle_of.get(frame["shot"])
            centre = (start + end) // 2
            if best is None or abs(frame["ms"] - centre) < abs(keyframes[best]["ms"] - centre):
                middle_of[frame["shot"]] = index
        report(20, "Reading keyframes")
        _hold(store, cancel)
        files = store.frames(path, [frame["ms"] for frame in keyframes], cancel=cancel) if info.get("video") else []
        now = step("keyframes", now)
        report(35, "Faces")
        poses = store.face_poses(path, [frame["ms"] for frame in keyframes], cancel) if files else {}
        if files and not store.available():
            notes.append("No face model is installed, so faces were not looked for.")
        now = step("faces", now)
        pictures = [_picture(file) for file in files]
        crops, crop_of = [], {}
        for index, (frame, picture) in enumerate(zip(keyframes, pictures)):
            if picture is None:
                continue
            height, width = picture.shape[:2]
            scale_x = width / max(1, int(info.get("width") or width))
            scale_y = height / max(1, int(info.get("height") or height))
            rows = poses.get(frame["ms"], [])
            boxes = [(float(r[0]) * scale_x, float(r[1]) * scale_y, float(r[2]) * scale_x, float(r[3]) * scale_y)
                     for r in rows]
            frame["faces"] = [[round(value / size, 3) for value, size in zip(box, (width, height, width, height))]
                              for box in boxes]
            main = _main_face(rows, scale_x, scale_y)
            frame["_boxes"] = boxes
            if main is not None and min(main[2], main[3]) >= MIN_FACE_PX and models.emotion is not None:
                x, y, w, h = main
                left, top = max(0, int(x - 0.1 * w)), max(0, int(y - 0.1 * h))
                right, bottom = min(width, int(x + 1.1 * w)), min(height, int(y + 1.1 * h))
                if right - left >= MIN_FACE_PX and bottom - top >= MIN_FACE_PX:
                    crop_of[index] = len(crops)
                    crops.append(cv2.cvtColor(picture[top:bottom, left:right], cv2.COLOR_BGR2RGB))
        if crops:
            _hold(store, cancel)
            found = expressions(models.emotion, crops)
            for index, place in crop_of.items():
                keyframes[index]["expression"] = found[place]
        elif models.emotion is None:
            notes.append("Face expressions were not read (the HSEmotion model is not installed).")
        now = step("expression", now)
        report(50, "What the pictures show")
        vectors = None
        shot_tags: list = [[] for _ in spans]
        middles = [middle_of[number] for number in range(len(spans)) if number in middle_of]
        if models.embedder is not None and files and middles:
            _hold(store, cancel)
            try:
                vectors = np.asarray(models.embedder.images([files[index] for index in middles]), dtype=np.float32)
                if getattr(models.embedder, "supports_text", False):
                    tag_vectors = np.asarray(_tag_vectors(models.embedder, TAG_WORDS, cache_dir), dtype=np.float32)
                    floor = float(getattr(models.embedder, "floor", 0.0) or 0.0)
                    for row, index in enumerate(middles):
                        shot_tags[keyframes[index]["shot"]] = pick_tags(tag_vectors @ vectors[row], TAG_WORDS,
                                                                       floor=floor)
            except engine.RenderCancelled:
                raise
            except Exception:  # noqa: BLE001 - a model that failed: novelty by colour, no tags
                vectors = None
                notes.append("The picture model failed, so shots have no tags.")
        elif models.embedder is None:
            notes.append("No picture model (SigLIP 2), so shots have no tags and the instruction is matched by "
                         "words only.")
        if vectors is None and pictures and middles:
            vectors = np.stack([_colour_vector(pictures[index]) if pictures[index] is not None
                                else np.zeros(128, np.float32) for index in middles]).astype(np.float32)
            vector_kind = "colour"
        else:
            vector_kind = "siglip" if vectors is not None else ""
        now = step("pictures", now)
        report(65, "Text and free areas")
        import burned_text
        for frame, picture in zip(keyframes, pictures):
            if picture is None:
                continue
            _hold(store, cancel)
            height, width = picture.shape[:2]
            boxes = burned_text.text_boxes(picture) if burned_text.available() else []
            frame["text"] = [[round(value / size, 3) for value, size in zip(box, (width, height, width, height))]
                             for box in boxes]
            frame["_text"] = boxes
        now = step("text", now)
        for frame, picture in zip(keyframes, pictures):
            if picture is None:
                continue
            person = _person_mask(models, picture) if frame.get("_boxes") else None
            full, busy = free_cells(picture, frame.pop("_boxes", []), frame.pop("_text", []), person)
            frame["cells"] = full
            frame["free"] = free_regions(full, busy)
        now = step("free", now)
        novelty = [0.0] * len(spans)
        if vectors is not None and len(vectors):
            normal = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
            shots_with = [keyframes[index]["shot"] for index in middles]
            for row in range(1, len(shots_with)):
                novelty[shots_with[row]] = round(float(1 - normal[row] @ normal[row - 1]), 3)
            if shots_with:
                novelty[shots_with[0]] = 0.5
        report(80, "The voice")
        voice_thread.join()
        _check(cancel)
        now = time.perf_counter()
        if voice_error:
            notes.append("The sound could not be read, so the voice energy is missing.")
        elif not voice_result:
            notes.append("The video has no sound.")
    finally:
        voice_thread.join()
    data = {
        "version": MAP_VERSION, "key": key, "path": str(path),
        "media": {"duration_ms": duration, "width": int(info.get("width") or 0),
                  "height": int(info.get("height") or 0), "fps": float(info.get("fps") or 0.0)},
        "settings": settings, "shot_method": used, "cuts": cuts, "spans": [list(span) for span in spans],
        "keyframes": keyframes, "middles": middles, "tags": shot_tags, "novelty": novelty,
        "vector_kind": vector_kind, "vectors": _vectors_text(vectors) if vectors is not None else "",
        "voice": voice_result, "notes": notes,
    }
    _write_cached(cache_dir, key, data)
    timings["analysis"] = round(time.perf_counter() - started, 3)
    return data


# ----------------------------------------------------------------------------- words and moments
_SENTENCE_END = re.compile(r"[.!?؟۔]$")


def segments_of(cues=(), words=()) -> list[dict]:
    """Transcript segments [{"start_ms", "end_ms", "text"}]: the cues as they are; without cues, the words joined
    into sentences (a sentence ends at . ! ? or a pause over 700 ms, or after 25 words)."""
    out = []
    for cue in sorted(cues or (), key=lambda item: int(item[0])):
        start, end, text = int(cue[0]), int(cue[1]), " ".join(str(cue[2]).split())
        if not text or end <= start:
            continue
        before = out[-1] if out else None
        if (before is not None and not _SENTENCE_END.search(before["text"].rstrip("\"'”’"))
                and start - before["end_ms"] <= 700 and end - before["start_ms"] <= 15_000):
            before["end_ms"], before["text"] = end, f"{before['text']} {text}"  # Subtitle lines into a sentence.
        else:
            out.append({"start_ms": start, "end_ms": end, "text": text})
    if out or not words:
        return out
    current: list = []
    for index, word in enumerate(words):
        current.append(word)
        following = words[index + 1] if index + 1 < len(words) else None
        text = str(word[2]).strip()
        if (following is None or _SENTENCE_END.search(text) or int(following[0]) - int(word[1]) > 700
                or len(current) >= 25):
            out.append({"start_ms": int(current[0][0]), "end_ms": int(current[-1][1]),
                        "text": " ".join(str(item[2]).strip() for item in current)})
            current = []
    return out


def _terms(text) -> set:
    import semantic_index
    return {word for word in semantic_index.words_of(text) if len(word) > 2}


def _protected_spans(protected) -> list[dict]:
    spans = []
    for item in protected or ():
        if isinstance(item, dict):
            start, end, kind = item.get("start_ms"), item.get("end_ms"), item.get("kind") or "recitation"
        else:
            start, end = item[0], item[1]
            kind = item[2] if len(item) > 2 else "recitation"
        if end is not None and start is not None and int(end) > int(start):
            spans.append({"start_ms": int(start), "end_ms": int(end), "kind": str(kind)})
    spans.sort(key=lambda item: item["start_ms"])
    for number, item in enumerate(spans, 1):
        item["id"] = f"P{number}"
    return spans


def _overlaps(start, end, spans) -> bool:
    return any(start < item["end_ms"] and item["start_ms"] < end for item in spans)


def _key_flags(segments, key_sentences) -> list[bool]:
    flags = [False] * len(segments)
    for item in key_sentences or ():
        if isinstance(item, bool):
            continue
        if isinstance(item, int):
            if 0 <= item < len(segments):
                flags[item] = True
        elif isinstance(item, str):
            match = re.fullmatch(r"S(\d+)", item.strip())
            if match and 1 <= int(match.group(1)) <= len(segments):
                flags[int(match.group(1)) - 1] = True
            else:
                wanted = " ".join(item.split()).lower()
                for index, segment in enumerate(segments):
                    if wanted and wanted in segment["text"].lower():
                        flags[index] = True
        else:
            start, end = int(item[0]), int(item[1])
            for index, segment in enumerate(segments):
                if segment["start_ms"] < end and start < segment["end_ms"]:
                    flags[index] = True
    return flags


def moment_scores(seconds: int, signals: dict, *, window_s: int = WINDOW_MS // 1000,
                  step_s: int = STEP_MS // 1000) -> tuple[list[tuple[int, float, dict]], list[str]]:
    """([(window start s, score 0..1, {signal: value})], the signals used). ``signals``: {name: per-second values
    0..1}; a signal that is missing or the same everywhere is left out and WEIGHTS re-weighted over the rest.
    instruction and energy are averaged over the window, the others take its highest value."""
    windows = []
    starts = list(range(0, max(1, seconds - window_s + 1), step_s)) or [0]
    values: dict = {}
    for name in WEIGHTS:
        series = signals.get(name)
        if not series:
            continue
        per = []
        for start in starts:
            part = series[start:start + window_s] or [0.0]
            per.append(sum(part) / len(part) if name in ("instruction", "energy") else max(part))
        if max(per) - min(per) > 1e-6:
            values[name] = per
    used = list(values)
    total = sum(WEIGHTS[name] for name in used)
    for index, start in enumerate(starts):
        parts = {name: round(values[name][index], 3) for name in used}
        score = sum(WEIGHTS[name] * parts[name] for name in used) / total if total else 0.0
        windows.append((start, round(score, 4), parts))
    return windows, used


def pick_moments(windows, protected_ms, *, count: int, gap_ms: int = MOMENT_GAP_MS,
                 window_ms: int = WINDOW_MS) -> list[tuple[int, int, float, dict]]:
    """The best windows, best first, each starting at least ``gap_ms`` from every chosen one, none touching a
    protected span: [(start ms, end ms, score, parts)]."""
    chosen = []
    for start, score, parts in sorted(windows, key=lambda item: (-item[1], item[0])):
        begin, end = start * 1000, start * 1000 + window_ms
        if score < MIN_MOMENT_SCORE or _overlaps(begin, end, protected_ms):
            continue
        if any(abs(begin - other[0]) < gap_ms for other in chosen):
            continue
        chosen.append((begin, end, score, parts))
        if len(chosen) >= count:
            break
    return chosen


def build(path, *, store, models: Models | None = None, provider=None, instruction: str = "", cues=(), words=(),
          protected=(), key_sentences=(), settings: dict | None = None, cache_dir=None, cancel=None,
          progress=None) -> dict:
    """The Video Map of one media file (plain data; text_view gives its short text). ``provider``: a seeing model
    from vision_models.vision_provider (None: shots are not described now - descriptions kept earlier are used).
    ``cues`` / ``words``: the transcript ([start, end, text] / [start, end, word], source ms); ``protected``:
    protected source ranges ([start, end] or {"start_ms", "end_ms", "kind"}); ``key_sentences``: segment numbers,
    "S3" ids, (start, end) pairs or quoted text the planner marked. A cancel raises RenderCancelled; a used-up
    budget raises ai_budget.BudgetStop (the detectors' work stays cached)."""
    np = _np()
    import vision_models
    timings: dict = {}
    started = time.perf_counter()
    warm = None
    if provider is not None and getattr(provider, "id", "") == "ollama":
        warm = threading.Thread(target=vision_models.keep_loaded, args=(provider,), name="video-map-warm",
                                daemon=True)
        warm.start()  # The cold load (17 s) overlaps the detectors.
    data = analyse(path, store=store, models=models, settings=settings, cache_dir=cache_dir, cancel=cancel,
                   progress=progress, timings=timings)
    models = models or Models()
    instruction = " ".join(str(instruction or "").split())
    query = None
    embedder = models.embedder
    if instruction and embedder is not None and getattr(embedder, "supports_text", False):
        try:
            query = np.asarray(embedder.texts([instruction]), dtype=np.float32).reshape(-1)
        except Exception:  # noqa: BLE001 - the words alone match the instruction
            query = None
    spans = [tuple(span) for span in data["spans"]]
    keyframes = data["keyframes"]
    notes = list(data.get("notes") or [])
    # Descriptions: one short line per shot from the seeing model, kept by the store.
    now = time.perf_counter()
    described = {}
    if provider is not None and getattr(provider, "id", "") in LOCAL_SEEING and models.release_card():
        timings["card_released"] = True  # The seeing model on this PC gets the whole graphics card.
    if provider is not None and data["media"]["width"]:
        if progress is not None:
            progress(85, "The seeing model looks at the shots")
        middle = {keyframes[index]["shot"]: keyframes[index]["ms"] for index in data.get("middles") or []}
        try:  # Each shot's middle keyframe: already in the store's frame cache from the decode.
            found = vision_models.describe_shots(store, provider, path, list(spans), cancel=cancel, lines=True,
                                                 duration_ms=data["media"]["duration_ms"],
                                                 frame_times=[middle.get(number) for number in range(len(spans))])
        except (vision_models.ProviderError, engine.MediaError) as error:
            notes.append(f"Shots were not described: {error}")
            found = vision_models.descriptions(store, path)
    else:
        found = vision_models.descriptions(store, path)
        if provider is None and not found and data["media"]["width"]:
            notes.append("No seeing model was used, so shots have no one-line description.")
    for item in found:
        described[(int(item["start_ms"]), int(item["end_ms"]))] = item
    timings["seeing"] = round(time.perf_counter() - now, 3)
    now = time.perf_counter()
    duration = int(data["media"]["duration_ms"]) or (spans[-1][1] if spans else 0)
    seconds = max(1, math.ceil(duration / 1000))
    protected_spans = _protected_spans(protected)
    segments = segments_of(cues, words)
    keys = _key_flags(segments, key_sentences)
    voice = data.get("voice") or {}
    energy = energy_curve(voice, words, cues)[:seconds]
    speech = (voice.get("speech") or [])[:seconds]
    # Per shot.
    shots = []
    starts = [span[0] for span in spans]
    by_shot: dict = {}
    for frame in keyframes:
        by_shot.setdefault(frame["shot"], []).append(frame)
    for number, (start, end) in enumerate(spans):
        frames = by_shot.get(number, [])
        faces = max((len(frame.get("faces") or []) for frame in frames), default=0)
        main = None
        for frame in frames:
            for box in frame.get("faces") or []:
                if main is None or box[2] * box[3] > main[2] * main[3]:
                    main = box
        expression = next((frame["expression"] for frame in sorted(
            frames, key=lambda item: abs(item["ms"] - (start + end) // 2)) if frame.get("expression")), None)
        free = None
        for frame in frames:
            names = set(frame.get("free") or [])
            free = names if free is None else free & names
        free_list = [name for name, _cells in REGIONS if name in (free or set())][:3]
        share = speech[start // 1000:max(start // 1000 + 1, -(-end // 1000))]
        talking = (sum(share) / len(share)) if share else 0.0
        part = energy[start // 1000:max(start // 1000 + 1, -(-end // 1000))]
        description = described.get((start, end)) or {}
        shot = {"id": f"H{number + 1}", "start_ms": start, "end_ms": end, "keyframes": [f["ms"] for f in frames],
                "faces": faces, "face_size": "", "face_at": "", "expression": "", "valence": None,
                "text_on_screen": any(frame.get("text") for frame in frames), "free": free_list,
                "tags": list(data["tags"][number]) if number < len(data["tags"]) else [],
                "novelty": data["novelty"][number] if number < len(data["novelty"]) else 0.0,
                "speech": round(talking, 2), "energy": round(sum(part) / len(part), 2) if part else 0.0,
                "description": str(description.get("description") or ""), "people": description.get("people"),
                "mood": str(description.get("mood") or ""),
                "protected": _overlaps(start, end, protected_spans)}
        if main is not None:
            x, _y, w, h = main
            shot["face_size"] = "close" if h >= 0.35 else "medium" if h >= 0.15 else "wide"
            centre = x + w / 2
            shot["face_at"] = "left" if centre < 0.38 else "right" if centre > 0.62 else "centre"
        if expression:
            shot["expression"], shot["valence"] = expression["label"], expression["valence"]
        shot["kind"] = "talk" if faces and shot["face_size"] in ("close", "medium") and talking >= 0.4 else "view"
        shots.append(shot)

    def shot_at(ms):
        return max(0, bisect.bisect_right(starts, ms) - 1)

    for index, segment in enumerate(segments):
        segment["id"] = f"S{index + 1}"
        segment["key"] = keys[index]
        segment["shot"] = shots[shot_at((segment["start_ms"] + segment["end_ms"]) // 2)]["id"] if shots else ""
        segment["protected"] = _overlaps(segment["start_ms"], segment["end_ms"], protected_spans)
    # Signals per second.
    signals: dict = {"energy": energy}
    similarity_note = ""
    if instruction:
        likeness = [0.0] * seconds
        vectors = _vectors_of(data.get("vectors") or "", len(data.get("middles") or []))
        if data.get("vector_kind") == "siglip" and vectors is not None and query is not None:
            normal = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
            raw = normal @ (query / max(float(np.linalg.norm(query)), 1e-9))
            low, high = float(raw.min()), float(raw.max())
            for row, index in enumerate(data["middles"]):
                number = keyframes[index]["shot"]
                value = (float(raw[row]) - low) / (high - low) if high - low > 1e-6 else 0.0
                for second in range(spans[number][0] // 1000, min(seconds, -(-spans[number][1] // 1000))):
                    likeness[second] = max(likeness[second], value)
        wanted = _terms(instruction)
        if wanted:  # Words too: what is said and what the shots were described as.
            for segment in segments:
                overlap = len(wanted & _terms(segment["text"])) / len(wanted)
                for second in range(segment["start_ms"] // 1000, min(seconds, -(-segment["end_ms"] // 1000))):
                    likeness[second] = max(likeness[second], overlap)
            for shot in shots:
                overlap = len(wanted & _terms(" ".join([shot["description"], *shot["tags"]]))) / len(wanted)
                for second in range(shot["start_ms"] // 1000, min(seconds, -(-shot["end_ms"] // 1000))):
                    likeness[second] = max(likeness[second], overlap)
        signals["instruction"] = likeness
    else:
        similarity_note = "no instruction"
    expression_change = [0.0] * seconds
    previous = None
    for frame in keyframes:
        if frame.get("expression"):
            value = frame["expression"]["valence"]
            if previous is not None:
                second = min(seconds - 1, frame["ms"] // 1000)
                expression_change[second] = max(expression_change[second], min(1.0, abs(value - previous) / 1.0))
            previous = value
    signals["expression"] = expression_change
    novelty = [0.0] * seconds
    for shot in shots[1:]:
        second = min(seconds - 1, shot["start_ms"] // 1000)
        novelty[second] = max(novelty[second], min(1.0, float(shot["novelty"]) * 2))
    signals["novelty"] = novelty
    if any(keys):
        key_series = [0.0] * seconds
        for segment in segments:
            if segment["key"]:
                for second in range(segment["start_ms"] // 1000, min(seconds, -(-segment["end_ms"] // 1000))):
                    key_series[second] = 1.0
        signals["key"] = key_series
    windows, used = moment_scores(seconds, signals)
    count = max(3, min(12, round(duration / 15000)))
    chosen = pick_moments(windows, protected_spans, count=count)
    moments = []
    for number, (begin, end, score, parts) in enumerate(chosen, 1):
        first, last = begin, end
        for segment in segments:  # Whole sentences where it costs at most 3 s more on either side.
            if segment["start_ms"] < begin < segment["end_ms"] and begin - segment["start_ms"] <= 3000:
                first = segment["start_ms"]
            if segment["start_ms"] < end < segment["end_ms"] and segment["end_ms"] - end <= 3000:
                last = segment["end_ms"]
        if _overlaps(first, last, protected_spans):
            first, last = begin, end
        last = min(last, duration) if duration else last
        reasons = sorted(parts, key=lambda name: -WEIGHTS[name] * parts[name])
        why = [SIGNAL_WORDS[name] for name in reasons if parts[name] >= 0.5][:3]
        moments.append({"id": f"M{number}", "start_ms": first, "end_ms": last, "score": round(score, 2),
                        "why": why, "signals": parts,
                        "shots": [shot["id"] for shot in shots if shot["start_ms"] < last and first < shot["end_ms"]],
                        "segments": [segment["id"] for segment in segments
                                     if segment["start_ms"] < last and first < segment["end_ms"]]})
    if not used:
        notes.append("No signal varied over the video, so the moments are only evenly spread guesses.")
    peaks = _energy_marks(energy, speech, protected_spans)
    timings["moments"] = round(time.perf_counter() - now, 3)
    timings["total"] = round(time.perf_counter() - started, 3)
    media = dict(data["media"])
    media["path"] = str(path)
    return {"version": MAP_VERSION, "key": data["key"], "media": media, "shot_method": data["shot_method"],
            "instruction": instruction, "shots": shots, "segments": segments, "moments": moments,
            "protected": protected_spans, "energy": energy, "energy_marks": peaks, "signals_used": used,
            "notes": notes + ([f"Moments without the instruction ({similarity_note})."] if similarity_note else []),
            "timings": timings}


def _energy_marks(energy, speech, protected) -> list[tuple[int, str]]:
    """Up to three peaks and two lows of the voice (8 s apart), as (second, word), in time order."""
    if not energy:
        return []
    order = sorted(range(len(energy)), key=lambda second: -energy[second])
    marks: list = []
    for second in order:
        if energy[second] < 0.6 or len(marks) >= 3:
            break
        if all(abs(second - other) >= 8 for other, _word in marks):
            marks.append((second, "peak" if energy[second] >= 0.8 else "high"))
    lows = 0
    for second in sorted(range(len(energy)), key=lambda second: energy[second]):
        if lows >= 2:
            break
        talking = speech[second] if second < len(speech) else 0.0
        if talking >= 0.5 and energy[second] <= 0.35 and all(abs(second - other) >= 8 for other, _w in marks):
            marks.append((second, "low"))
            lows += 1
    for item in protected:
        marks = [mark for mark in marks
                 if not item["start_ms"] <= mark[0] * 1000 < item["end_ms"] or mark[1] == "low"]
    return sorted(marks)


# ----------------------------------------------------------------------------- the short text
def _clip(text: str, words: int) -> str:
    parts = str(text).split()
    return " ".join(parts[:words]) + ("..." if len(parts) > words else "")


SHOT_LEGEND = ("SHOTS (id time kind | face: count size/place/expression | \"what is seen\" | free: empty areas "
               "for graphics | txt: words on screen | tags)")


def _shot_line(shot: dict, *, tags: bool = True) -> str:
    fields = [f"{shot['id']} {clock(shot['start_ms'])}-{clock(shot['end_ms'])} {shot['kind']}"]
    if shot["faces"]:
        fields.append(f"face:{shot['faces']} " + "/".join(part for part in (shot["face_size"], shot["face_at"],
                                                                             shot["expression"]) if part))
    if shot["description"]:
        fields.append(f'"{_clip(shot["description"], 8)}"')
    fields.append("free:" + (",".join(shot["free"]) if shot["free"] else "-"))
    if shot["text_on_screen"]:
        fields.append("txt")
    if tags and shot["tags"]:
        fields.append(",".join(shot["tags"]))
    if shot.get("protected"):
        fields.append("PROTECTED")
    return " ".join(fields)


def _header(vmap: dict, start_ms=None, end_ms=None) -> list[str]:
    media = vmap["media"]
    shots = vmap["shots"]
    duration = int(media.get("duration_ms") or 0)
    with_faces = sum(shot["end_ms"] - shot["start_ms"] for shot in shots if shot["faces"])
    talk_ms = sum(shot["end_ms"] - shot["start_ms"] for shot in shots if shot["speech"] >= 0.5)
    first = (f"VIDEO {clock(duration)} {media.get('width')}x{media.get('height')} | {len(shots)} shots "
             f"({vmap.get('shot_method')}) | faces {round(100 * with_faces / max(1, duration))} % | speech "
             f"{round(100 * talk_ms / max(1, duration))} %")
    if not vmap.get("energy"):
        first += " | no sound"
    lines = [first]
    if vmap.get("instruction"):
        lines.append(f'INSTRUCTION "{_clip(vmap["instruction"], 30)}"')
    if vmap.get("protected"):
        lines.append("PROTECTED (no cut, speed change, music or effect inside): " + " | ".join(
            f"{item['id']} {clock(item['start_ms'])}-{clock(item['end_ms'])} {item['kind']}"
            for item in vmap["protected"]))
    if start_ms is not None:
        lines.append(f"PART {clock(start_ms)}-{clock(end_ms)}")
    return lines


def _render(vmap: dict, start_ms: int, end_ms: int, *, segment_limit: int, describe_words: int,
            tags: bool = True, per_moment: int = 3) -> str:
    def inside(item):
        return item["start_ms"] < end_ms and start_ms < item["end_ms"]

    whole = start_ms <= 0 and end_ms >= int(vmap["media"].get("duration_ms") or 0)
    lines = _header(vmap, None if whole else start_ms, None if whole else end_ms)
    lines.append(SHOT_LEGEND)
    for shot in vmap["shots"]:
        if inside(shot):
            line = _shot_line({**shot, "description": _clip(shot["description"], describe_words)
                               if describe_words else ""}, tags=tags)
            lines.append(line)
    moments = [moment for moment in vmap["moments"] if inside(moment)]
    in_moments = {segment for moment in moments for segment in moment["segments"][:per_moment]}
    segments = [segment for segment in vmap["segments"] if inside(segment)]
    shown = [segment for segment in segments if segment["key"] or segment["id"] in in_moments]
    rest = [segment for segment in segments if segment not in shown]
    if segment_limit and rest:
        step = max(1, len(rest) // segment_limit)
        shown += rest[::step][:segment_limit]
    shown.sort(key=lambda item: item["start_ms"])
    if shown:
        lines.append(f"WORDS ({len(segments)} segments here, {len(shown)} shown, key ones *)")
        for segment in shown:
            mark = " *" if segment["key"] else ""
            lines.append(f'{segment["id"]} {clock(segment["start_ms"])} "{_clip(segment["text"], 14)}"{mark}')
    marks = [mark for mark in vmap.get("energy_marks") or [] if start_ms <= mark[0] * 1000 < end_ms]
    if marks:
        lines.append("ENERGY " + " | ".join(f"{clock(second * 1000)} {word}" for second, word in marks))
    if moments:
        lines.append("MOMENTS (best first; none inside PROTECTED)")
        for moment in moments:
            why = " + ".join(moment["why"]) or "steady"
            lines.append(f"{moment['id']} {clock(moment['start_ms'])}-{clock(moment['end_ms'])} {moment['score']:.2f} "
                         f"{why} | {' '.join(moment['shots'][:3])} {' '.join(moment['segments'][:3])}".rstrip())
    return "\n".join(lines)


def tokens(text: str) -> int:
    from ai_budget import count_tokens
    return count_tokens(text)


def text_view(vmap: dict, *, start_ms: int | None = None, end_ms: int | None = None,
              max_tokens: int = TEXT_TOKENS) -> str:
    """The short text of the map (or of the part start_ms..end_ms): the header, one line per shot, the key words,
    the energy marks and the moments, all with their IDs. Made to fit ``max_tokens`` by showing fewer plain
    segments, fewer words of each moment, shorter shot descriptions, no tags, then no descriptions (what is seen
    goes last: the words are fetched by command, the pictures are not)."""
    start = 0 if start_ms is None else int(start_ms)
    end = int(vmap["media"].get("duration_ms") or 0) if end_ms is None else int(end_ms)
    end = max(end, max((shot["end_ms"] for shot in vmap["shots"]), default=end)) if end_ms is None else end
    text = ""
    for segment_limit, per_moment, describe_words, tags in (
            (TEXT_SEGMENTS, 3, 8, True), (5, 2, 8, True), (0, 1, 8, True), (0, 0, 8, True), (0, 0, 6, True),
            (0, 0, 6, False), (0, 0, 0, False)):
        text = _render(vmap, start, end, segment_limit=segment_limit, describe_words=describe_words, tags=tags,
                       per_moment=per_moment)
        if tokens(text) <= max_tokens:
            return text
    return text


def text_chunks(vmap: dict, max_tokens: int = TEXT_TOKENS) -> list[str]:
    """The map's text in time chunks that each fit ``max_tokens`` (a long talk), cut at shot edges; one chunk when
    the whole fits."""
    whole = text_view(vmap, max_tokens=max_tokens)
    if tokens(whole) <= max_tokens:
        return [whole]
    shots = vmap["shots"]
    chunks, first = [], 0
    while first < len(shots):
        last = first
        best = None
        while last < len(shots):
            text = text_view(vmap, start_ms=shots[first]["start_ms"], end_ms=shots[last]["end_ms"],
                             max_tokens=max_tokens)
            if tokens(text) > max_tokens and best is not None:
                break
            best = (last, text)
            if tokens(text) > max_tokens:
                break
            last += 1
        chunks.append(best[1])
        first = best[0] + 1
    return chunks


__all__ = ["AgreementNeeded", "KEYFRAME_MS", "MIN_SHOT_MS", "MODELS", "Models", "TAG_WORDS", "VideoMapError",
           "WEIGHTS", "analyse", "build", "clean_cuts", "configure", "cuts_from_probabilities", "detect_shots",
           "download_model", "energy_curve", "expressions", "free_cells", "free_regions", "keyframe_times",
           "load_models", "model_status", "moment_scores", "pick_moments", "pick_tags", "pitch_track",
           "segments_of", "snap", "text_chunks", "text_view", "tokens", "transnet_probabilities", "valence",
           "voice_seconds"]
