"""Semantic media index (plan v2 Phase C "Semantic media index and B-roll proposals", step 18): find shots by what
they show, or - without the picture model - by their names, folders, the asset library's tags and notes, and the
words spoken in them.

    index_file(path, embedder=, store=, cache_dir=)   one embedding per shot of one media file, cached by its hash
    build_index(project, embedder=, ...)              every shot of the Media Bin's pictures and the asset library's
    search(project, text, ...)                         ranked shots with scores (cosine for pictures); the words
                                                       search when the picture model is not here
    words_search(project, text, ...)                   the search by names, folders, tags, notes and spoken words

How a file is indexed: its shots come from the shot detector (vision.VisionStore.shots, the same FFmpeg scene filter
as planner.scene_changes); a shot longer than MAX_SHOT_MS is looked at in equal parts; each shot's middle frame
(VisionStore.frames) becomes one vector from the picture model, normalised so a dot product is the cosine. The
vectors are kept in <data>/cache/semantic/<model>/<file hash>.npz (vision.content_key: the size and the first and
last MiB), so a file is never looked at twice.

The picture model is SigLIP 2 (Apache-2.0, multilingual text) as an ONNX export through ONNX Runtime. It is never
downloaded by itself: download_model asks for the owner's agreement, and refuses until the file's size and SHA-256
are recorded in MODELS (docs/research/semantic-index.md). A file put in <data>/models/semantic by hand is only used
when its SHA-256 matches the recorded one. Search by text with the model also needs the `tokenizers` package (the
model's own tokenizer); without it, the model still finds shots that look like a chosen picture.

Without the model everything still works through the words search, at a lower confidence, with the note
NO_MODEL_NOTE. Urdu and Arabic words are compared through text_fold.fold_script (spelling variants as one form).
"""

from __future__ import annotations

import logging
import math
import os
from pathlib import Path
import re
import threading
import uuid

from checksums import file_sha256
from text_fold import fold_script

CACHE_VERSION = 1
MAX_SHOT_MS = 20_000          # A longer shot is looked at in equal parts of at most this.
MAX_SHOTS_PER_FILE = 400      # More shots than this: the longest are kept (a very long file is not one index row
#                               per second).
VISUAL_TYPES = ("Video", "Image")
LIBRARY_KINDS = ("image", "video")
DEFAULT_TOP = 10
MAX_TOP = 100
MAX_QUERY = 300
# The words search's weights: where a word was found. Its scores are scaled down (WORDS_SCALE) because a name says
# less about a picture than the picture itself.
WORD_WEIGHTS = {"name": 1.0, "tag": 1.0, "folder": 0.8, "notes": 0.7, "spoken": 0.7}
WORDS_SCALE = 0.6
SPOKEN_BEFORE_MS = 1000       # A spoken word's shot (when the shots are not known): from 1 s before the word ...
SPOKEN_AFTER_MS = 3000        # ... to 3 s after it.
NO_MODEL_NOTE = ("Found by names, folders, tags and spoken words only. Install the picture model for search by what "
                 "is seen (docs/research/semantic-index.md).")
NO_TEXT_NOTE = ("The picture model is here, but search by words needs its tokenizer (the optional `tokenizers` "
                "package); names, folders, tags and spoken words were searched instead.")
PARTLY_NOTE = ("Some media is not indexed by picture yet (Find Shots > Index Pictures); it was searched by names, "
               "folders, tags and spoken words.")

MODEL_ROOT = ("models", "semantic")
# The picture model: SigLIP 2 base (Google, Apache-2.0), multilingual text through the Gemma tokenizer, as the
# onnx-community ONNX export (two 8-bit graphs and the tokenizer), pinned to one revision. Sizes and SHA-256 were
# recorded on 14 November 2026 from the downloaded files; each matches the SHA-256 Hugging Face publishes for it
# (docs/research/semantic-index.md).
_HF_REVISION = "ba1f3b0843f24bc5417d38e19c37b287d719b2f4"
_HF = f"https://huggingface.co/onnx-community/siglip2-base-patch16-224-ONNX/resolve/{_HF_REVISION}/"
MODELS = {
    "siglip2-base-224": {
        "title": "SigLIP 2 base (224 px, multilingual)",
        "source": (f"onnx-community/siglip2-base-patch16-224-ONNX revision {_HF_REVISION[:8]} "
                   "(google/siglip2-base-patch16-224)"),
        "revision": _HF_REVISION,
        "licence": "Apache-2.0",
        "size_mb": 394,
        "image_size": 224,
        "text_length": 64,
        # The B-roll bar (broll.threshold), measured on 24 frames and 78 queries (docs/research/semantic-index.md,
        # 14 November 2026): a text-picture cosine under "floor" is never believed, and the best shot must stand
        # "margin" above the anchor's median score (right answers 0.07-0.14; a word that shows nothing: 0.09 at most).
        "floor": 0.07,
        "margin": 0.055,
        "files": {
            "vision": {"file": "vision_model_quantized.onnx", "url": _HF + "onnx/vision_model_quantized.onnx",
                       "size": 94_553_333,
                       "sha256": "5f2b401c1a4fc095702a5d45348e17ad46c4f87064085365b43c6e8eaa5c0070"},
            "text": {"file": "text_model_quantized.onnx", "url": _HF + "onnx/text_model_quantized.onnx",
                     "size": 283_438_275,
                     "sha256": "3a0603d3a00c05a80a6ded4743c16aaac7b1e62cdcc7e362e7ce418659b96400"},
            "tokenizer": {"file": "tokenizer.json", "url": _HF + "tokenizer.json", "size": 34_363_039,
                          "sha256": "cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322"},
        },
    },
}
DEFAULT_MODEL = "siglip2-base-224"

# Set by the window (Find Shots, Propose B-roll) so the commands find the caches, the model and the library;
# None: the words search over the project's own Media Bin only (the command examples, a model's plan).
CACHE_DIR = None    # <data>/cache/semantic
DATA_DIR = None     # The data folder: the model lives in <data>/models/semantic, the asset library in <data>/library.
STORE = None        # A vision.VisionStore for shots and frames.
EMBEDDER = None     # Tests: an embedder object used instead of the model.

_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*")


class SemanticIndexError(RuntimeError):
    """A plain-words problem with the picture model or an index."""


class AgreementNeeded(SemanticIndexError):
    """The model download needs the owner's yes; the message is the question to ask."""


def _np():
    import numpy
    return numpy


def configure(*, data_dir=None, cache_dir=None, store=None) -> None:
    """The window's folders and vision store for the commands (media.search_semantic, broll.propose)."""
    global CACHE_DIR, DATA_DIR, STORE
    DATA_DIR = Path(data_dir) if data_dir else None
    CACHE_DIR = Path(cache_dir) if cache_dir else None
    STORE = store


# ----- words ----------------------------------------------------------------------------------------------------------
def words_of(text) -> list[str]:
    """The words of a text, compared form: lower case, Urdu / Arabic variants folded, "_" "-" "." as spaces, a
    camelCase name split, and an English plural's "s" taken off a long word."""
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(text or ""))
    out = []
    for word in _WORD.findall(fold_script(text).casefold()):
        if word.isascii() and len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        out.append(word)
    return out


def _matches(query_word: str, words: set) -> bool:
    if query_word in words:
        return True
    if len(query_word) < 4:
        return False
    return any(len(word) >= 4 and (word.startswith(query_word) or query_word.startswith(word)) for word in words)


# ----- shots ----------------------------------------------------------------------------------------------------------
def shots_of(cuts, duration_ms: int, still: bool = False) -> list[list[int]]:
    """[[start_ms, end_ms, key_ms], ...]: the stretches between the cuts, a long one in equal parts, each with its
    middle as the key frame. A still picture is one shot whose key frame is 0."""
    duration = int(duration_ms or 0)
    if still or duration <= 0:
        return [[0, max(duration, 1), 0]]
    edges = [0] + sorted({int(cut) for cut in cuts if 0 < int(cut) < duration}) + [duration]
    shots = []
    for start, end in zip(edges, edges[1:]):
        parts = max(1, math.ceil((end - start) / MAX_SHOT_MS))
        step = (end - start) / parts
        for index in range(parts):
            low, high = start + round(index * step), start + round((index + 1) * step)
            if high > low:
                shots.append([low, high, (low + high) // 2])
    if len(shots) > MAX_SHOTS_PER_FILE:
        keep = sorted(sorted(shots, key=lambda shot: shot[0] - shot[1])[:MAX_SHOTS_PER_FILE])
        shots = keep
    return shots


# ----- the embedders --------------------------------------------------------------------------------------------------
def normalized(vectors):
    """Rows scaled to length 1 (a zero row stays zero), as float32."""
    np = _np()
    array = np.asarray(vectors, dtype=np.float32)
    if array.ndim == 1:
        array = array[None, :]
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    return (array / np.where(norms > 0, norms, 1.0)).astype(np.float32)


def _pick_output(session, preferred) -> int:
    names = [item.name for item in session.get_outputs()]
    for name in preferred:
        if name in names:
            return names.index(name)
    shapes = [item.shape for item in session.get_outputs()]
    return next((index for index, shape in enumerate(shapes) if len(shape) == 2), 0)


class ModelEmbedder:
    """SigLIP 2 through ONNX Runtime: ``images(paths)`` and ``texts(texts)`` give normalised vectors (one row
    each). ``supports_text`` is False without the tokenizer. ``floor``: the lowest believable cosine; ``margin``:
    how far above the median score a believable match stands (None: broll's spread rule)."""

    def __init__(self, vision, text=None, tokenizer=None, *, key: str = DEFAULT_MODEL):
        entry = MODELS[key]
        self.key = key
        self.vision = vision
        self.text = text
        self.tokenizer = tokenizer
        self.size = int(entry["image_size"])
        self.length = int(entry["text_length"])
        self.floor = float(entry["floor"])
        self.margin = float(entry["margin"]) if entry.get("margin") is not None else None
        self.supports_text = text is not None and tokenizer is not None
        self._vision_output = _pick_output(vision, ("image_embeds", "pooler_output"))
        self._text_output = _pick_output(text, ("text_embeds", "pooler_output")) if text is not None else 0

    def _pixels(self, path):
        np = _np()
        import cv2
        data = np.fromfile(str(path), dtype=np.uint8)
        picture = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if picture is None:
            raise SemanticIndexError(f"{Path(path).name} could not be read as a picture.")
        picture = cv2.cvtColor(cv2.resize(picture, (self.size, self.size), interpolation=cv2.INTER_AREA),
                               cv2.COLOR_BGR2RGB)
        values = (picture.astype(np.float32) / 255.0 - 0.5) / 0.5      # SigLIP: mean 0.5, spread 0.5
        return values.transpose(2, 0, 1)

    def images(self, paths):
        np = _np()
        name = self.vision.get_inputs()[0].name
        rows = []
        for path in paths:
            output = self.vision.run(None, {name: self._pixels(path)[None].astype(np.float32)})[self._vision_output]
            rows.append(np.asarray(output, dtype=np.float32).reshape(-1))
        return normalized(rows) if rows else np.zeros((0, 1), dtype=np.float32)

    def texts(self, texts):
        np = _np()
        if not self.supports_text:
            raise SemanticIndexError(NO_TEXT_NOTE)
        rows = []
        inputs = self.text.get_inputs()
        for text in texts:
            ids = list(self.tokenizer.encode(str(text).casefold()).ids)[:self.length]
            ids += [0] * (self.length - len(ids))                       # SigLIP pads to its fixed length.
            feed = {inputs[0].name: np.asarray([ids], dtype=np.int64)}
            output = self.text.run(None, feed)[self._text_output]
            rows.append(np.asarray(output, dtype=np.float32).reshape(-1))
        return normalized(rows)


# ----- the model on disk ----------------------------------------------------------------------------------------------
def model_folder(data_dir, key: str = DEFAULT_MODEL) -> Path:
    return Path(data_dir).joinpath(*MODEL_ROOT, key)


def recorded(key: str = DEFAULT_MODEL) -> bool:
    """Whether every file of the model has its size and SHA-256 recorded (only then may it be fetched or used)."""
    return all(len(item["sha256"]) == 64 and item["size"] for item in MODELS[key]["files"].values())


def agreement_text(key: str = DEFAULT_MODEL) -> str:
    entry = MODELS[key]
    return (f"Find Shots can search by what is seen with {entry['title']}: about {entry['size_mb']} MB from "
            f"{entry['source']}, licence {entry['licence']}. Every file is checked against its recorded SHA-256 "
            "before it is used, and it runs on this PC only; nothing is sent anywhere. Download it now?")


def model_status(data_dir, key: str = DEFAULT_MODEL) -> tuple[dict | None, str]:
    """({part: path} when the model may be used, else None; why not, in plain words)."""
    if data_dir is None:
        return None, "No data folder is set."
    folder = model_folder(data_dir, key)
    files = MODELS[key]["files"]
    paths = {part: folder / item["file"] for part, item in files.items()}
    if not paths["vision"].is_file():
        return None, "The picture model is not on this PC."
    if not recorded(key):
        return None, ("The picture model's checksums are not recorded yet (docs/research/semantic-index.md), so its "
                      "files are not used.")
    usable = {}
    for part, path in paths.items():
        if path.is_file():
            if not _verified(path, files[part]["sha256"]):
                return None, f"The picture model's {files[part]['file']} does not match its recorded checksum."
            usable[part] = path
    return usable, ""


# The picture model is loaded ONCE and kept (architecture audit, 17 Nov 2026: every search, every Find Shots window and
# every B-roll proposal hashed the model files again and built new ONNX sessions - on the window's thread when the
# dialog opened). A file's checksum is checked once for its size and time; a changed file is checked and loaded again.
_VERIFIED: dict = {}   # (path, size, mtime_ns, expected sha256): whether the file matched
_LOADED: dict = {}     # (model folder, key): (the files' sizes and times, the embedder)
_LOAD_LOCK = threading.Lock()


def _verified(path, sha256: str) -> bool:
    stat = path.stat()
    marker = (str(path), stat.st_size, stat.st_mtime_ns, sha256)
    if marker not in _VERIFIED:
        _VERIFIED[marker] = file_sha256(path) == sha256
    return _VERIFIED[marker]


def model_present(data_dir, key: str = DEFAULT_MODEL) -> tuple[bool, str]:
    """Whether the picture model's files are here and its checksums recorded - a quick look for a window (no file
    is read or hashed, nothing is loaded); the files are checked when the model is first used."""
    if data_dir is None:
        return False, "No data folder is set."
    if not (model_folder(data_dir, key) / MODELS[key]["files"]["vision"]["file"]).is_file():
        return False, "The picture model is not on this PC."
    if not recorded(key):
        return False, ("The picture model's checksums are not recorded yet (docs/research/semantic-index.md), so its "
                       "files are not used.")
    return True, ""


def load_embedder(data_dir, key: str = DEFAULT_MODEL):
    """A ModelEmbedder when the checked model files and ONNX Runtime are here; None otherwise (the words search).
    Loaded once and kept while its files stay the same."""
    if EMBEDDER is not None:
        return EMBEDDER
    with _LOAD_LOCK:  # Two callers at once (a search and the window's warm-up) load it once.
        paths, _why = model_status(data_dir, key)
        if not paths:
            return None
        stamp = tuple(sorted((part, path.stat().st_size, path.stat().st_mtime_ns) for part, path in paths.items()))
        place = (str(model_folder(data_dir, key)), key)
        kept = _LOADED.get(place)
        if kept is not None and kept[0] == stamp:
            return kept[1]
        import onnx_runtime
        if not onnx_runtime.available():
            return None
        try:
            vision = onnx_runtime.session(paths["vision"])
            text = onnx_runtime.session(paths["text"]) if "text" in paths else None
            tokenizer = None
            if "tokenizer" in paths:
                try:
                    from tokenizers import Tokenizer
                    tokenizer = Tokenizer.from_file(str(paths["tokenizer"]))
                except Exception:  # noqa: BLE001 - the optional package is missing: search by picture still works
                    tokenizer = None
            embedder = ModelEmbedder(vision, text, tokenizer, key=key)
        # A damaged file or an unknown graph: the words search works alone.
        except Exception as quiet_error:  # noqa: BLE001
            logging.getLogger("cutroom").warning(
                'The picture model could not be loaded; search uses words only: %s', quiet_error)
            return None
        _LOADED[place] = (stamp, embedder)
        return embedder


def warm_up(data_dir=None) -> None:
    """Load the picture model on a background thread (a window that may search soon calls this when it opens), so
    the first search does not wait on the window's thread."""
    folder = DATA_DIR if data_dir is None else data_dir
    if EMBEDDER is not None or folder is None or not model_present(folder)[0]:
        return
    threading.Thread(target=load_embedder, args=(folder,), name="cutroom-semantic-warm-up", daemon=True).start()


def download_model(data_dir, key: str = DEFAULT_MODEL, *, agreed: bool = False, fetch=None, progress=None,
                   cancel_event=None) -> Path:
    """Fetch the model's files into <data>/models/semantic/<key> - only with the owner's agreement and only once
    every file's size and SHA-256 are recorded in MODELS (until then it refuses in plain words). ``fetch(url,
    target, size, sha256, progress=, cancel_event=)`` is ai_local.download when not given."""
    if key not in MODELS:
        raise SemanticIndexError("Unknown picture model.")
    if not recorded(key):
        raise SemanticIndexError("The picture model's checksums are not recorded yet, so Cutroom does not fetch it "
                                 "(docs/research/semantic-index.md says how to add them). Find Shots works without "
                                 "it, by names, folders, tags and spoken words.")
    if agreed is not True:
        raise AgreementNeeded(agreement_text(key))
    if fetch is None:
        from ai_local import download as fetch
    folder = model_folder(data_dir, key)
    folder.mkdir(parents=True, exist_ok=True)
    for item in MODELS[key]["files"].values():
        target = folder / item["file"]
        fetch(item["url"], target, item["size"], item["sha256"], progress=progress, cancel_event=cancel_event)
        if not target.is_file() or file_sha256(target) != item["sha256"]:
            target.unlink(missing_ok=True)
            raise SemanticIndexError(f"{item['file']} did not match its recorded checksum, so it was removed.")
    return folder


# ----- one file's index -----------------------------------------------------------------------------------------------
def _key_of(path) -> str:
    import vision
    return vision.content_key(path)


def _cache_file(cache_dir, embedder_key: str, path) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(embedder_key))[:60] or "model"
    return Path(cache_dir) / safe / f"v{CACHE_VERSION}-{_key_of(path)[:40]}.npz"


def read_cached(path, embedder_key: str, cache_dir) -> dict | None:
    """A file's index from the cache ({"shots", "vectors", "cached": True}), or None when it has none (nothing is
    computed)."""
    if not cache_dir:
        return None
    np = _np()
    try:
        cache = _cache_file(cache_dir, embedder_key, path)
    except Exception:  # noqa: BLE001 - a missing file has no index
        return None
    if not cache.is_file():
        return None
    try:
        with np.load(cache, allow_pickle=False) as data:
            shots = [[int(value) for value in row] for row in data["shots"]]
            vectors = np.asarray(data["vectors"], dtype=np.float32)
        if len(shots) != len(vectors):
            return None
        return {"shots": shots, "vectors": vectors, "cached": True}
    except (OSError, ValueError, KeyError):
        return None


def index_file(path, *, embedder, store, cache_dir=None, cancel=None) -> dict:
    """{"shots": [[start, end, key_ms]], "vectors": (shots x dims) normalised, "cached": bool} for one media file:
    its shots (store.shots), the middle frame of each (store.frames) and one vector per frame (embedder.images).
    Read from <cache_dir> when the same content was indexed by the same model before."""
    np = _np()
    cached = read_cached(path, embedder.key, cache_dir)
    if cached is not None:
        return cached
    info = store.info(path, cancel)
    still = bool(info.get("still"))
    cuts = [] if still else store.shots(path, cancel)
    shots = shots_of(cuts, int(info.get("duration_ms") or 0), still)
    frames = store.frames(path, [shot[2] for shot in shots], cancel=cancel)
    vectors = normalized(embedder.images(frames))
    if cache_dir:
        cache = _cache_file(cache_dir, embedder.key, path)
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache.parent / f".{cache.stem}.{uuid.uuid4().hex}.part"
            with temporary.open("wb") as handle:
                np.savez(handle, shots=np.asarray(shots, dtype=np.int64), vectors=vectors)
            os.replace(temporary, cache)
        except OSError:
            pass  # Indexed again next time.
    return {"shots": shots, "vectors": vectors, "cached": False}


# ----- what can be searched -------------------------------------------------------------------------------------------
def media_items(project, library=None, exclude_sources=()) -> list[dict]:
    """Every picture that can be searched: the Media Bin's videos and images (not graphics or compositions) and the
    asset library's images and videos. A plain record each (origin, ids, path, name, folder, tags, notes, licence,
    credit, duration, still, spoken words)."""
    items = []
    skip = set(exclude_sources)
    for source in project.sources:
        if (source.id in skip or source.media_type not in VISUAL_TYPES or not source.has_video
                or source.graphic is not None):
            continue
        path = Path(source.path)
        items.append({"origin": "bin", "source_id": source.id, "asset_id": "", "path": str(source.path),
                      "name": source.name, "folder": " ".join([source.bin, path.parent.name, path.stem]),
                      "tags": "", "notes": "", "licence": "", "credit": "",
                      "duration_ms": int(source.duration_ms or 0), "still": source.media_type == "Image",
                      "spoken": [list(word) for word in (source.transcript_words or [])]})
    if library is not None:
        try:
            records = library.assets()
        except Exception:  # noqa: BLE001 - an unreadable library is an empty one
            records = []
        in_bin = {os.path.normcase(os.path.abspath(item["path"])) for item in items}
        for record in records:
            if record.get("kind") not in LIBRARY_KINDS:
                continue
            path = library.path(record)
            if os.path.normcase(os.path.abspath(path)) in in_bin:
                continue
            provenance = record.get("provenance") or {}
            items.append({"origin": "library", "source_id": "", "asset_id": record.get("id", ""),
                          "path": str(path), "name": record.get("name", ""),
                          "folder": " ".join([str(record.get("original_name", "")), Path(path).parent.name]),
                          "tags": " ".join(str(tag) for tag in record.get("tags", [])),
                          "notes": " ".join(str(provenance.get(key, "")) for key in ("source", "credit", "author")),
                          "licence": str(provenance.get("license", "")), "credit": str(provenance.get("credit", "")),
                          "duration_ms": int(record.get("duration_ms") or 0), "still": record.get("kind") == "image",
                          "spoken": []})
    return items


def _hit(item, shot, score: float, method: str, why: str) -> dict:
    return {"origin": item["origin"], "source_id": item["source_id"], "asset_id": item["asset_id"],
            "name": item["name"], "path": item["path"], "start_ms": int(shot[0]), "end_ms": int(shot[1]),
            "key_ms": int(shot[2]), "still": bool(item["still"]), "score": round(float(score), 4), "method": method,
            "why": why, "licence": item["licence"], "credit": item["credit"]}


def _whole(item, shots=None) -> list[int]:
    if shots:
        return list(shots[0])
    if item["still"]:
        return [0, max(1, item["duration_ms"] or 5000), 0]
    end = min(item["duration_ms"] or MAX_SHOT_MS, MAX_SHOT_MS)
    return [0, max(1, end), max(1, end) // 2]


def words_search(project, text: str, *, library=None, exclude_sources=(), shots_of_item=None, items=None) -> list:
    """The search without the picture model: each query word found in a picture's name, folder, file name, tags,
    notes or spoken words. Score = WORDS_SCALE x the share of query words found, each weighted by where it was
    found (WORD_WEIGHTS). A spoken word gives the shot it was said in (its known shot, else -1 s to +3 s around
    it). ``shots_of_item(item)`` gives a file's known shots (from the picture index) or None."""
    query = list(dict.fromkeys(words_of(text)))
    if not query:
        return []
    hits = []
    for item in items if items is not None else media_items(project, library, exclude_sources):
        shots = shots_of_item(item) if shots_of_item else None
        found = {}
        for field in ("name", "tag", "folder", "notes"):
            words = set(words_of(item["tags"] if field == "tag" else item[field]))
            for word in query:
                if _matches(word, words):
                    found[word] = max(found.get(word, 0.0), WORD_WEIGHTS[field])
        if found:
            score = WORDS_SCALE * sum(found.values()) / len(query)
            places = ", ".join(sorted(found))
            hits.append(_hit(item, _whole(item, shots), score, "words", f"name, folder or tags: {places}"))
        spoken = {}
        for start, end, said in item["spoken"]:
            words = set(words_of(said))
            for word in query:
                if word not in found and _matches(word, words):
                    spoken.setdefault(int(start), set()).add(word)
        for start, words in sorted(spoken.items()):
            share = (len(words) + len(found)) / len(query)
            shot = next((list(s) for s in shots or () if s[0] <= start < s[1]), None) or [
                max(0, start - SPOKEN_BEFORE_MS), start + SPOKEN_AFTER_MS, start]
            if item["duration_ms"]:
                shot[1] = min(shot[1], item["duration_ms"])
            if shot[1] <= shot[0]:
                continue
            score = WORDS_SCALE * min(1.0, share) * WORD_WEIGHTS["spoken"]
            hits.append(_hit(item, shot, score, "words", f"said: {', '.join(sorted(words))}"))
    hits.sort(key=lambda hit: (-hit["score"], hit["name"], hit["start_ms"]))
    return hits


# ----- the whole project's index --------------------------------------------------------------------------------------
class Index:
    """Every indexed shot as ``entries`` (one plain record each) and ``vectors`` (one row each, normalised);
    ``pending``: the items with no picture index yet (the words search covers them)."""

    def __init__(self, entries, vectors, pending, shots_by_path):
        self.entries = entries
        self.vectors = vectors
        self.pending = pending
        self.shots_by_path = shots_by_path

    def __len__(self) -> int:
        return len(self.entries)

    def scores(self, query_vector):
        """The cosine of every shot with a (normalised) query vector, in entry order."""
        np = _np()
        if not len(self.entries):
            return np.zeros(0, dtype=np.float32)
        return self.vectors @ normalized(query_vector)[0]


def build_index(project, *, embedder, store=None, cache_dir=None, library=None, exclude_sources=(), compute=True,
                cancel=None, progress=None) -> Index:
    """The picture index of the Media Bin and the asset library. ``compute`` False reads the cache only (a search
    never runs FFmpeg or the model on new files: Find Shots > Index Pictures does that in the background); a file
    that cannot be read is left to the words search."""
    np = _np()
    items = media_items(project, library, exclude_sources)
    entries, blocks, pending, shots_by_path = [], [], [], {}
    for number, item in enumerate(items):
        if cancel is not None and cancel.is_set():
            import media_engine
            raise media_engine.RenderCancelled("Operation cancelled.")
        result = None
        try:
            if compute and store is not None:
                result = index_file(item["path"], embedder=embedder, store=store, cache_dir=cache_dir,
                                    cancel=cancel)
            else:
                result = read_cached(item["path"], embedder.key, cache_dir)
        except Exception as error:  # noqa: BLE001 - one unreadable file never stops the index
            if type(error).__name__ == "RenderCancelled":
                raise
            result = None
        if result is None or not len(result["shots"]):
            pending.append(item)
        else:
            shots_by_path[item["path"]] = result["shots"]
            for shot in result["shots"]:
                entries.append({"item": item, "shot": shot})
            blocks.append(result["vectors"])
        if progress:
            progress(round(100 * (number + 1) / max(1, len(items))))
    vectors = np.concatenate(blocks) if blocks else np.zeros((0, 1), dtype=np.float32)
    return Index(entries, vectors, pending, shots_by_path)


def picture_hits(index: Index, query_vector, top: int = DEFAULT_TOP, *, why: str = "") -> list:
    """The ``top`` best shots of the index for a query vector, best first, one row per shot."""
    np = _np()
    scores = index.scores(query_vector)
    order = np.argsort(-scores, kind="stable")[:max(0, int(top))]
    return [_hit(index.entries[i]["item"], index.entries[i]["shot"], float(scores[i]), "picture",
                 why or "looks like it") for i in order]


def query_vector(embedder, text: str = "", image=None):
    """The model's vector for a text or a picture file; None when the model cannot read that kind of query."""
    if image:
        return embedder.images([image])
    if text and getattr(embedder, "supports_text", False):
        return embedder.texts([text])
    return None


def search(project, text: str = "", *, image=None, top: int = DEFAULT_TOP, embedder=None, store=None,
           cache_dir=None, library=None, exclude_sources=(), compute: bool = False) -> dict:
    """{"hits": [...], "method": "picture" | "words" | "picture and words", "note": "..."}: ranked shots for a text
    (any language the model knows) or a picture. With the picture model: cosine scores over the indexed shots,
    and the words search for the media not indexed yet; without it: the words search alone, with NO_MODEL_NOTE."""
    if not isinstance(text, str) or len(text) > MAX_QUERY:
        raise ValueError(f"Search for at most {MAX_QUERY} characters of text.")
    if type(top) is not int or not 1 <= top <= MAX_TOP:
        raise ValueError(f"Ask for 1 to {MAX_TOP} results.")
    if not text.strip() and not image:
        raise ValueError("Type what the shot should show.")
    vector = query_vector(embedder, text, image) if embedder is not None else None
    if vector is None:
        note = NO_MODEL_NOTE if embedder is None else NO_TEXT_NOTE
        hits = words_search(project, text, library=library, exclude_sources=exclude_sources)[:top]
        return {"hits": hits, "method": "words", "note": note}
    index = build_index(project, embedder=embedder, store=store, cache_dir=cache_dir, library=library,
                        exclude_sources=exclude_sources, compute=compute)
    if not len(index):
        hits = words_search(project, text, items=index.pending)[:top] if text.strip() else []
        return {"hits": hits, "method": "words", "note": PARTLY_NOTE}
    hits = picture_hits(index, vector, top)
    method, note = "picture", ""
    if index.pending and text.strip():
        extra = words_search(project, text, items=index.pending)
        hits = sorted(hits + extra, key=lambda hit: -hit["score"])[:top]
        method, note = "picture and words", PARTLY_NOTE
    return {"hits": hits, "method": method, "note": note}


def library_or_none():
    """The asset library of DATA_DIR, or None."""
    if DATA_DIR is None:
        return None
    try:
        from asset_library import AssetLibrary
        return AssetLibrary(DATA_DIR)
    except Exception:  # noqa: BLE001 - no library is an empty one
        return None


def current_embedder():
    return EMBEDDER if EMBEDDER is not None else (load_embedder(DATA_DIR) if DATA_DIR is not None else None)


# ----- the Editor command ---------------------------------------------------------------------------------------------
def search_semantic(self, text: str, top: int = DEFAULT_TOP) -> dict:
    """Find shots in the Media Bin (and the asset library, when the window has opened Find Shots) by what they show
    (the picture model, on the shots already indexed) or by names, folders, tags and spoken words. Returns {"hits":
    ranked shots (name, ids, path, start_ms / end_ms / key_ms in the media, score, method, why, licence), "method",
    "note"}. Changes nothing."""
    return search(self.project, text, top=top, embedder=current_embedder(), store=STORE, cache_dir=CACHE_DIR,
                  library=library_or_none(), compute=False)


def attach(editor_class) -> None:
    """Give the Editor the media.search_semantic command method."""
    if getattr(editor_class, "search_semantic", None) is None:
        editor_class.search_semantic = search_semantic


__all__ = ["AgreementNeeded", "DEFAULT_MODEL", "Index", "MODELS", "ModelEmbedder", "NO_MODEL_NOTE",
           "SemanticIndexError", "agreement_text", "attach", "build_index", "configure", "download_model",
           "index_file", "load_embedder", "media_items", "model_present", "model_status", "normalized",
           "picture_hits", "query_vector", "read_cached", "search", "shots_of", "warm_up", "words_of", "words_search"]

