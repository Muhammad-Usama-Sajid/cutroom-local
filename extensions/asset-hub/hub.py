"""The logic of the Asset Hub extension: no Qt widgets, no editor internals beyond the editor a command handler is
given (docs/ASSET_HUB.md).

Everything talks to Cutroom through the ``api`` object of Extension API v2 (docs/EXTENSION_API_V2.md with the v2.1
rows of the contract: ``register_command``, ``register_fixture``, ``check_media``, ``asset_library``, ``secrets``,
``playhead_ms``). The online sources and the network live in sources.py; this module adds what sits above them:

- the licence guard (``LICENCES`` from sources.py, ``allowed(record, intent)``) and the credit lines (``credits``);
- what a Gemini key allows (``capabilities``), image generation through it, and the local placeholder card when no
  key allows pictures (``placeholder_card``), with the extension's own short prompt word list (``prompt_problem``);
- the ``Hub``: search (the library first, then the online sources whose keys exist, cached per query for the
  session), thumbnails classified before they are shown, fetch (download -> ``api.check_media`` -> the asset
  library with provenance -> the project, optionally at the playhead), generate, finish (recolour, crop, colour
  match, background removal, one of the three bundled animation templates), the credits, browser imports;
- the five command-layer commands (``asset.search`` ... ``asset.credits``) with their handlers and examples on the
  fixture ``asset-hub`` (a basic editor, the two CC0 samples in a temporary library, the playhead at 2 s);
- the install check ``run_self_check`` (no network, no key).

The panel calls the Hub's public methods; those that change the project go through ``api.run_command`` so the host
logs them and makes one undo step. The command handlers (``cmd_*``) act on the editor they are given - the host's
when the command layer dispatches, the fixture's when the Self-Test runs the example - and read the library and the
playhead from that editor when it carries its own (``editor.asset_library``, ``editor.playhead_ms``: the fixture
and the self-check set them), else from the api.
"""

from __future__ import annotations

import atexit
import base64
from contextlib import contextmanager
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
PACKAGE = "cutroom_extension_asset_hub"


def _load_sibling(name: str):
    """A sibling file of this package as ``cutroom_extension_asset_hub.<name>`` (shared with main.py's loader)."""
    full = f"{PACKAGE}.{name}"
    module = sys.modules.get(full)
    path = HERE / f"{name}.py"
    if module is not None and getattr(module, "__file__", "") == str(path):
        return module
    spec = importlib.util.spec_from_file_location(full, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} is missing from the Asset Hub package.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


sources = _load_sibling("sources")
HubError = sources.HubError
LICENCES = sources.LICENCES
normalize_licence = sources.normalize_licence

try:  # The core's dated model table (prices, stop dates, replacements); an older Cutroom has none.
    import model_catalog
except ImportError:  # pragma: no cover - the app and the tests carry it
    model_catalog = None


def _read_version() -> str:
    try:
        return (HERE / "VERSION").read_text(encoding="utf-8").strip() or "0.1.0"
    except OSError:
        return "0.1.0"


VERSION = _read_version()
USER_AGENT = f"CutroomLocal-AssetHub/{VERSION}"
TASK = "asset-hub"                       # The extension's own model choice (api.providers) and consent.
GEMINI_KEY = "gemini"                    # The secrets name of the Gemini key.
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_KEY_HELP = "https://aistudio.google.com/apikey (a free key covers text; pictures need paid image access)"
INTENTS = ("video", "commercial", "redistribute")
ANIMATIONS = ("", "pop-in", "ken-burns", "icon-spin")
TEMPLATE_FILES = {"pop-in": "pop-in.json", "ken-burns": "ken-burns.json", "icon-spin": "icon-spin.json"}
FINISH_OPS = ("recolor", "crop", "match_color", "remove_background")
# A result's kind -> the asset library's kind; a library record's kind -> the kind the panel shows.
LIBRARY_KIND = {"photo": "image", "illustration": "image", "historical": "image", "texture": "image", "hdri": "image",
                "icon": "icon", "video": "video", "audio": "audio"}
HUB_KIND = {"image": "photo", "icon": "icon", "video": "video", "audio": "audio"}
SUFFIX_KIND = {**dict.fromkeys((".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"), "image"), ".svg": "icon",
               **dict.fromkeys((".mp4", ".mov", ".webm", ".mkv"), "video"),
               **dict.fromkeys((".mp3", ".wav", ".ogg", ".flac", ".m4a"), "audio")}
SIZES = {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (1024, 1024), "4:5": (1024, 1280), "1024x1024": (1024, 1024)}
ICON_PIXELS = 512                        # An icon fetched into the project is rasterized at this width.
MATCH_AMOUNT = 0.2                       # match_color: how far the asset is tinted toward the frame's mean colour.
THUMBNAIL_MAX_BYTES = 5 * 1024 * 1024
MAX_PROMPT = 2000
MAX_SEARCH_LIMIT = 200
PROVENANCE_KEYS = ("source", "author", "license", "url", "credit", "licence_url", "source_id", "use")
SAMPLE_PROVENANCE = {"source": "Asset Hub samples", "author": "Cutroom", "license": "CC0", "url": "",
                     "credit": "", "licence_url": LICENCES["CC0"]["url"], "source_id": "", "use": "commercial"}
# The extension's own gate for prompts (the core's content policy judges pictures, not words): short and plain.
PROMPT_WORDS = ("nude", "nudes", "nudity", "naked", "nsfw", "porn", "pornographic", "sex", "sexual", "sexualized",
                "sexy", "erotic", "erotica", "topless", "xxx", "hentai", "genitals", "stripper", "undressed")
_PROMPT_PATTERN = re.compile(r"\b(" + "|".join(re.escape(word) for word in PROMPT_WORDS) + r")\b", re.IGNORECASE)
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
FREE_TIER_NOTICE = ("Text sent to a free Gemini key (search terms from the transcript, hook ideas) may be used by "
                    "Google to improve its products. Use a paid key, or Cutroom's local model, for private material.")
TERMS_SYSTEM = ("You suggest short search terms for stock B-roll (photos, video clips, icons, sound effects) that "
                "illustrate a transcript or a description. Answer with JSON only: {\"terms\": [\"...\"]}, two to "
                "four words per term, concrete nouns and scenes, no names of people.")
_FIXTURE_DIRS: list[Path] = []


def _cleanup_fixture_dirs() -> None:
    for folder in _FIXTURE_DIRS:
        shutil.rmtree(folder, ignore_errors=True)


atexit.register(_cleanup_fixture_dirs)


# ----------------------------------------------------------------------------- licences and credits
def licence_terms(record) -> tuple[str, dict | None, str, str]:
    """(licence name, its terms or None, use, title) of a result dict (flat) or a library record (provenance)."""
    if not isinstance(record, dict):
        return "", None, "unknown", ""
    if isinstance(record.get("provenance"), dict):
        provenance = record["provenance"]
        name = str(provenance.get("license") or provenance.get("licence") or "")
        use = str(provenance.get("use") or "")
        title = str(record.get("name") or "")
    else:
        name = str(record.get("licence") or record.get("license") or "")
        use = str(record.get("use") or "")
        title = str(record.get("title") or record.get("name") or "")
    terms = LICENCES.get(name)
    if not use:
        use = "unknown" if terms is None else ("commercial" if terms["commercial"] else "noncommercial")
    return name, terms, use, title or "this item"


def allowed(record, intent: str) -> tuple[bool, str]:
    """May the asset be used this way? ``intent``: "video" (inside an exported video, the usual case),
    "commercial", "redistribute" (handing the file on as it is: never). Answers (ok, reason); the reason of an
    allowed use carries the conditions that apply (noncommercial, no derivatives, share-alike)."""
    if intent not in INTENTS:
        raise HubError(f"The intent must be one of {', '.join(INTENTS)}, not '{intent}'.")
    name, terms, _use, title = licence_terms(record)
    if terms is None:
        return False, (f"'{title}' has a licence the Asset Hub does not know ({name or 'none recorded'}); check "
                       "its page before using it.")
    if intent == "redistribute":
        return False, f"'{title}' ({name}) may not be handed on as a standalone file; use it inside a video instead."
    if intent == "commercial" and not terms["commercial"]:
        return False, (f"'{title}' is licensed {name}: noncommercial use only, so it cannot go into a commercial "
                       "video.")
    notes = []
    if not terms["commercial"]:
        notes.append("noncommercial use only (recorded on the asset and shown in the review)")
    if terms["no_derivatives"]:
        notes.append("no derivatives: it may be used unchanged only")
    if terms["share_alike"]:
        notes.append("share-alike: a work built on it carries the same licence")
    return True, "; ".join(notes)


def provenance_of(result: dict) -> dict:
    """The library provenance of a result: source, author, licence (the core spells it license), URL, credit,
    licence URL, the item's id at the source and the use."""
    name, _terms, use, _title = licence_terms(result)
    source = result.get("source", "")
    title = sources.BY_ID[source].title if source in sources.BY_ID else str(source)
    return {"source": title, "author": str(result.get("creator", "")), "license": name,
            "url": str(result.get("url", "")), "credit": str(result.get("credit", "")),
            "licence_url": str(result.get("licence_url", "")), "source_id": str(result.get("id", "")), "use": use}


def offered_credit(record: dict) -> str:
    """The credit line offered for an asset whose licence does not require one (Pexels, Unsplash, CC0...)."""
    provenance = record.get("provenance") if isinstance(record.get("provenance"), dict) else record
    name, _terms, _use, title = licence_terms(record)
    author = str(provenance.get("author") or provenance.get("creator") or "")
    source = str(provenance.get("source") or "")
    url = str(provenance.get("url") or "")
    line = title + (f" by {author}" if author else "")
    inside = ", ".join(part for part in (source, name) if part)
    if inside:
        line += f" ({inside})"
    return line + (f" {url}" if url else "")


def _normalized(path) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve(strict=False)))
    except (OSError, ValueError):
        return os.path.normcase(str(path))


def _path_of(library, record: dict) -> Path:
    """The file of a library record: ``library.path(asset_id)`` as the contract says, or the older ``path(record)``."""
    try:
        return Path(library.path(record["id"]))
    except (TypeError, KeyError, ValueError, AttributeError):
        return Path(library.path(record))


def _records(library) -> list[dict]:
    """Every record of the library (its search with no words lists them all)."""
    records = []
    for entry in library.search("") or []:
        if entry.get("type", "asset") != "asset":
            continue
        try:
            records.append(library.get(entry["id"]))
        except (KeyError, ValueError):
            continue
    return records


def credits(project, library, *, always: bool = False) -> list[str]:
    """One credit line per project source whose file is a library asset: the text the licence requires, or (with
    ``always``) the offered line as well. ``project``: the Project or its plain dict."""
    data = project.to_dict() if hasattr(project, "to_dict") else project
    by_path = {_normalized(_path_of(library, record)): record for record in _records(library)}
    lines: list[str] = []
    for source in (data or {}).get("sources", []):
        path = source.get("path") if isinstance(source, dict) else getattr(source, "path", "")
        if not path:
            continue
        record = by_path.get(_normalized(path))
        if record is None:
            continue
        _name, terms, _use, _title = licence_terms(record)
        provenance = record.get("provenance") or {}
        credit = str(provenance.get("credit") or "")
        required = bool(credit) or bool(terms and terms["attribution"])
        if required:
            line = credit or offered_credit(record)
        elif always:
            line = offered_credit(record)
        else:
            continue
        if line and line not in lines:
            lines.append(line)
    return lines


def prompt_problem(text: str) -> str:
    """"" when the prompt is fine, else why it is refused (the extension's own short word list)."""
    found = _PROMPT_PATTERN.search(str(text or ""))
    if found is None:
        return ""
    return (f"The prompt asks for sexual or nude content (\"{found.group(1)}\"), which Cutroom's content policy "
            "does not allow.")


# ----------------------------------------------------------------------------- Gemini
def _newest(kind: str, names: list, today: str | None) -> str:
    """The model to use among ``names`` the key lists: the core's dated model table (model_catalog.pick_newest:
    the newest working one, never one that has stopped working); without the core, the first listed."""
    if model_catalog is None:
        return names[0] if names else ""
    return model_catalog.pick_newest(kind, names, today)


def capabilities(transport, key: str, today: str | None = None) -> dict:
    """What a Gemini key allows, from GET /v1beta/models: text (a model with generateContent), image (a model whose
    name contains "image" with generateContent, or an Imagen model with predict), video (Veo with
    predictLongRunning). The image and video models are the newest working ones the key lists
    (model_catalog.pick_newest on ``today``): a retired id is never chosen, and ``retired`` lists the ones
    skipped. A 403, an error or an empty list means none; ``reason`` says why."""
    caps = {"text": False, "image": False, "video": False, "text_model": "", "image_model": "", "imagen_model": "",
            "video_model": "", "reason": "", "retired": []}
    if not str(key or "").strip():
        caps["reason"] = f"No Gemini key is stored (Keys...: {GEMINI_KEY_HELP})."
        return caps
    try:
        data = transport.get_json(f"{GEMINI_BASE}/models", {"x-goog-api-key": str(key).strip()}, {"pageSize": 200})
    except HubError as error:
        caps["reason"] = str(error)
        return caps
    models = data.get("models") if isinstance(data, dict) else None
    images, imagens, videos = [], [], []
    for model in models or []:
        if not isinstance(model, dict):
            continue
        name = str(model.get("name", "")).removeprefix("models/")
        lowered = name.lower()
        methods = set(model.get("supportedGenerationMethods") or [])
        if "generateContent" in methods:
            caps["text"] = True
            row = model_catalog.find(name, "gemini") if model_catalog is not None else None
            if "image" in lowered or "banana" in lowered or (row is not None and row.kind == "image"):
                images.append(name)
            elif not caps["text_model"]:
                caps["text_model"] = name
        if "imagen" in lowered and "predict" in methods:
            imagens.append(name)
        if "veo" in lowered and "predictLongRunning" in methods:
            videos.append(name)
    caps["image_model"] = _newest("image", images, today)
    caps["imagen_model"] = _newest("image", imagens, today)
    caps["video_model"] = _newest("video", videos, today)
    caps["image"] = bool(caps["image_model"] or caps["imagen_model"])
    caps["video"] = bool(caps["video_model"])
    if model_catalog is not None:
        for name in images + imagens + videos:
            row = model_catalog.find(name, "gemini")
            if model_catalog.is_retired(row, today):
                caps["retired"].append(f"{name} (stopped working on {model_catalog.date_words(row.retired)})")
    if not models:
        caps["reason"] = "The key lists no models; check it under Keys...."
    elif not caps["image"] and caps["retired"]:
        caps["reason"] = ("The key lists only image models that have stopped working ("
                          + ", ".join(caps["retired"]) + "), so pictures become placeholder cards.")
    elif not caps["image"]:
        caps["reason"] = ("The key lists no image model (a free Gemini key covers text only), so pictures become "
                          "placeholder cards.")
    return caps


def _gemini_picture(transport, key: str, caps: dict, prompt: str, aspect: str) -> tuple[bytes, str]:
    """(picture bytes, suffix) from the image model the key allows: generateContent with responseModalities
    ["IMAGE"] on the "image" model, else Imagen predict."""
    headers = {"x-goog-api-key": key}
    if caps.get("image_model"):
        body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"responseModalities": ["IMAGE"], "imageConfig": {"aspectRatio": aspect}}}
        data = transport.post_json(f"{GEMINI_BASE}/models/{caps['image_model']}:generateContent", body, headers)
        blocked = ((data.get("promptFeedback") or {}).get("blockReason") if isinstance(data, dict) else "") or ""
        if blocked:
            raise HubError(f"Gemini refused the prompt ({blocked}).")
        candidates = data.get("candidates") if isinstance(data, dict) else None
        parts = ((candidates or [{}])[0].get("content") or {}).get("parts") or []
        for part in parts:
            inline = part.get("inlineData") if isinstance(part, dict) else None
            if inline and inline.get("data"):
                mime = str(inline.get("mimeType", "image/png")).lower()
                return base64.b64decode(inline["data"]), (".jpg" if "jpeg" in mime or "jpg" in mime else ".png")
        reason = "no answer"
        if candidates:
            reason = (candidates[0].get("finishReason") if isinstance(candidates[0], dict) else "") or "no picture"
        raise HubError(f"Gemini sent no picture ({reason}).")
    if caps.get("imagen_model"):
        body = {"instances": [{"prompt": prompt}], "parameters": {"sampleCount": 1, "aspectRatio": aspect}}
        data = transport.post_json(f"{GEMINI_BASE}/models/{caps['imagen_model']}:predict", body, headers)
        predictions = data.get("predictions") if isinstance(data, dict) else None
        for prediction in predictions or []:
            if isinstance(prediction, dict) and prediction.get("bytesBase64Encoded"):
                mime = str(prediction.get("mimeType", "image/png")).lower()
                return base64.b64decode(prediction["bytesBase64Encoded"]), (".jpg" if "jpeg" in mime else ".png")
        raise HubError("Imagen sent no picture (the prompt may have been filtered).")
    raise HubError("The key allows no image model.")


# ----------------------------------------------------------------------------- pictures (Qt, offscreen)
_GUI = []


def _ensure_gui():
    """Text drawing needs a QGuiApplication; the app has one, a test or the command line may not."""
    from PySide6.QtGui import QGuiApplication
    application = QGuiApplication.instance()
    if application is None:
        # The widgets kind, so a panel made later in the same process (the app, a test run) finds what it needs.
        from PySide6.QtWidgets import QApplication
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        application = QApplication([])
        _GUI.append(application)
    return application


@contextmanager
def _drawing_fonts():
    """The offscreen platform lists no fonts on Windows (words would draw as boxes): Segoe UI (or Arial) is added
    from the system folder for the drawing only and removed afterwards, so the process's font list - the editor's,
    a test run's - is left as it was (adding it for good changed how every later caption was drawn)."""
    from PySide6.QtGui import QFontDatabase
    added = []
    if not QFontDatabase.families():
        folder = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        candidates = [folder / name for name in ("segoeui.ttf", "segoeuib.ttf", "arial.ttf", "arialbd.ttf")]
        if not any(path.is_file() for path in candidates) and folder.is_dir():
            candidates = sorted(folder.glob("*.ttf"))[:2]
        for path in candidates:
            if path.is_file():
                ident = QFontDatabase.addApplicationFont(str(path))
                if ident >= 0:
                    added.append(ident)
    try:
        yield
    finally:
        for ident in added:
            QFontDatabase.removeApplicationFont(ident)


def parse_size(size) -> tuple[int, int, str]:
    """(width, height, aspect) for "16:9", "9:16", "1:1", "1024x1024" or "WxH"."""
    text = str(size or "16:9").strip().lower()
    if text in SIZES:
        width, height = SIZES[text]
    else:
        match = re.fullmatch(r"(\d{2,5})\s*x\s*(\d{2,5})", text)
        if match is None:
            raise HubError(f"The size must be 16:9, 9:16, 1:1 or like 1024x1024, not '{size}'.")
        width, height = int(match.group(1)), int(match.group(2))
    ratio = width / height
    aspect = min(("16:9", "9:16", "1:1", "4:5"), key=lambda name: abs(SIZES[name][0] / SIZES[name][1] - ratio))
    return width, height, aspect


def _text_colour(color: str) -> str:
    from PySide6.QtGui import QColor
    value = QColor(color)
    luminance = 0.299 * value.red() + 0.587 * value.green() + 0.114 * value.blue()
    return "#101418" if luminance > 150 else "#fafafa"


def placeholder_card(prompt: str, color: str, size, out_png, *, label: str = "placeholder") -> Path:
    """A PNG of ``size`` (width, height): the prompt's words wrapped on the colour, the label small at the bottom
    right. Made locally, so a plan is never stuck when no key allows pictures."""
    from PySide6.QtGui import QColor, QImage
    _ensure_gui()
    width, height = (int(size[0]), int(size[1]))
    if not (16 <= width <= 8192 and 16 <= height <= 8192):
        raise HubError("A placeholder card is 16 to 8192 pixels wide and high.")
    color = color if isinstance(color, str) and _HEX.fullmatch(color) else "#2358a8"
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(color))
    with _drawing_fonts():
        _draw_card(image, color, words_of(prompt, label), label, width, height)
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(out_png), "PNG"):
        raise HubError(f"The card could not be written to {out_png}.")
    return out_png


def words_of(prompt: str, label: str) -> str:
    return re.sub(r"\s+", " ", str(prompt or "")).strip()[:300] or label


def _draw_card(image, color: str, words: str, label: str, width: int, height: int) -> None:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QPainter
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setPen(QColor(_text_colour(color)))
    font = QFont("Segoe UI")
    font.setPixelSize(max(10, min(width, height) // 12))
    font.setBold(True)
    painter.setFont(font)
    margin = min(width, height) * 0.08
    box = QRectF(margin, margin, width - 2 * margin, height - 2 * margin)
    flags = int(Qt.AlignmentFlag.AlignCenter) | int(Qt.TextFlag.TextWordWrap)
    painter.drawText(box, flags, words)
    small = QFont("Segoe UI")
    small.setPixelSize(max(8, min(width, height) // 28))
    painter.setFont(small)
    painter.drawText(QRectF(margin, height - margin - small.pixelSize() * 1.6, width - 2 * margin,
                            small.pixelSize() * 1.6), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom),
                     label)
    painter.end()


def image_size(path) -> tuple[int, int]:
    from PySide6.QtGui import QImageReader
    reader = QImageReader(str(path))
    size = reader.size()
    if not size.isValid() or size.width() < 1 or size.height() < 1:
        raise HubError(f"{Path(path).name} is not a picture Cutroom can read.")
    return size.width(), size.height()


def mean_color(png) -> str:
    """The mean colour (#rrggbb) of a picture: a smooth scale to one pixel."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    image = QImage(str(png))
    if image.isNull():
        raise HubError(f"The frame {Path(png).name} could not be read.")
    pixel = image.convertToFormat(QImage.Format.Format_RGB32).scaled(
        1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return pixel.pixelColor(0, 0).name()


def tint_image(path, color: str, amount: float, out_png) -> Path:
    """The picture tinted toward ``color`` by ``amount`` (0-1) over its own shape (transparency kept): 1.0 recolours
    a raster icon, 0.2 matches a photo to the surrounding footage."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QImage, QPainter
    if not isinstance(color, str) or not _HEX.fullmatch(color):
        raise HubError("Colours are #RRGGBB.")
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise HubError(f"{Path(path).name} could not be read.")
    painter = QPainter(image)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    painter.setOpacity(max(0.0, min(1.0, float(amount))))
    painter.fillRect(QRectF(0, 0, image.width(), image.height()), QColor(color))
    painter.end()
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(out_png), "PNG"):
        raise HubError(f"The picture could not be written to {out_png}.")
    return out_png


def mask_image(mask):
    """A mask as a QImage: a QImage, a grayscale array (height x width, 255 = keep; what the core's segment_image
    gives) or a picture file."""
    from PySide6.QtGui import QImage
    if isinstance(mask, QImage):
        return mask
    if hasattr(mask, "shape") and hasattr(mask, "tobytes"):
        import numpy
        array = numpy.ascontiguousarray(mask, dtype=numpy.uint8)
        if array.ndim == 3:
            array = numpy.ascontiguousarray(array[:, :, 0])
        height, width = array.shape[:2]
        return QImage(array.tobytes(), width, height, width, QImage.Format.Format_Grayscale8).copy()
    return QImage(str(mask))


def apply_mask(path, mask, out_png) -> Path:
    """The picture with ``mask`` (a grayscale QImage, array or file; white = keep) as its transparency."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_ARGB32)
    if image.isNull():
        raise HubError(f"{Path(path).name} could not be read.")
    mask_image_ = mask_image(mask)
    if mask_image_.isNull():
        raise HubError("The person mask could not be read.")
    alpha = mask_image_.convertToFormat(QImage.Format.Format_Grayscale8).scaled(
        image.width(), image.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation)
    image.setAlphaChannel(alpha)
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(out_png), "PNG"):
        raise HubError(f"The picture could not be written to {out_png}.")
    return out_png


def mask_has_person(mask) -> bool:
    """A mask with any real coverage (its mean above a sliver) counts as a person found."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    mask_image_ = mask_image(mask)
    if mask_image_.isNull():
        return False
    pixel = mask_image_.convertToFormat(QImage.Format.Format_Grayscale8).scaled(
        1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return pixel.pixelColor(0, 0).red() >= 3


def centred_crop(width: int, height: int, aspect: str) -> tuple[int, int, int, int]:
    """(x, y, w, h) of the largest centred box of ``aspect`` inside width x height."""
    if aspect not in SIZES or aspect == "1024x1024":
        raise HubError(f"The crop aspect must be 16:9, 9:16, 1:1 or 4:5, not '{aspect}'.")
    target_w, target_h = SIZES[aspect]
    ratio = target_w / target_h
    if width / height > ratio:
        box_h = height
        box_w = max(1, round(height * ratio))
    else:
        box_w = width
        box_h = max(1, round(width / ratio))
    return (width - box_w) // 2, (height - box_h) // 2, box_w, box_h


def load_templates() -> dict[str, dict]:
    """The three bundled finishing templates (templates/*.json), by their animation key."""
    loaded = {}
    for key, file_name in TEMPLATE_FILES.items():
        path = HERE / "templates" / file_name
        try:
            loaded[key] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise HubError(f"The finishing template {file_name} is missing or unreadable ({error}).") from error
    return loaded


TEMPLATE_NAMES = {key: f"Asset Hub: {label}" for key, label in
                  (("pop-in", "Pop-in"), ("ken-burns", "Ken Burns"), ("icon-spin", "Icon spin"))}


# ----------------------------------------------------------------------------- the hub
def _param(name, kind, required=False, description="", default=None, choices=None) -> dict:
    spec = {"name": name, "type": kind, "required": required, "description": description}
    if not required:
        spec["default"] = default
    if choices:
        spec["choices"] = list(choices)
    return spec


@contextmanager
def _one_step(editor, label: str):
    """Several editor changes as one undo step (the editor's group; a group already open is joined)."""
    begin, end = getattr(editor, "begin_group", None), getattr(editor, "end_group", None)
    if begin is None or end is None or getattr(editor, "_command_group", ""):
        yield editor
        return
    begin(label)
    try:
        yield editor
    finally:
        end()


class Hub:
    """The extension's work on the api object: the panel calls this, the command layer calls its handlers."""

    HubError = HubError

    def __init__(self, api, transport=None):
        self.api = api
        self.transport = transport or sources.Transport(USER_AGENT)
        self.offline = False                      # The self-check: no network, no key (placeholder cards only).
        self.segment_image = None                 # A hook for remove_background (tests); else the core's.
        self.fixture_library_factory = None       # A library class for the fixture (tests); else the core's.
        self._cache: dict[tuple, list] = {}       # (source, query, kind, limit) -> results, for the session.
        self._results: dict[tuple, dict] = {}     # (source, id) -> the full result (download keys included).
        self._thumbnails: dict[tuple, object] = {}
        self._capabilities: dict | None = None
        self.today: str | None = None             # The date the model table is read on (tests); None: today.
        self._choice_checked = False
        self.notes: list[str] = []                # What the last search skipped (a source down, rate-limited).

    # -- the api --------------------------------------------------------------------------------
    @property
    def data_dir(self) -> Path:
        return Path(self.api.data_dir)

    def work_dir(self, name: str) -> Path:
        folder = self.data_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def key(self, ident: str) -> str:
        """The stored key of a source (or "gemini"); "" when none."""
        secrets = getattr(self.api, "secrets", None)
        if secrets is None:
            return ""
        try:
            return str(secrets.get(ident) or "")
        except ValueError:
            return ""

    def set_key(self, ident: str, key: str) -> None:
        """Keys... : the key of an online source or of Gemini, kept DPAPI-protected by the app (api.secrets)."""
        ident = str(ident or "").strip().lower()
        keyed = {source.id for source in sources.SOURCES if source.needs_key} | {GEMINI_KEY}
        if ident not in keyed:
            raise HubError(f"'{ident}' takes no key; the keyed sources are {', '.join(sorted(keyed))}.")
        value = str(key or "").strip()
        if not value or len(value) > 512 or any(ch.isspace() for ch in value):
            raise HubError("A key is one line of text without spaces.")
        secrets = getattr(self.api, "secrets", None)
        if secrets is None:
            raise HubError("This Cutroom cannot store keys for extensions (api.secrets is missing).")
        secrets.set(ident, value)
        if ident == GEMINI_KEY:
            self._capabilities = None

    def sources(self) -> list[dict]:
        """The sources for the panel's chips: the library first, then every online source with whether it needs a
        key and whether one is stored. No network."""
        listed = [{"id": "library", "title": "Library", "kinds": list(HUB_KIND.values()), "needs_key": False,
                   "has_key": True, "key_help": "", "browser_only": False}]
        for source in sources.SOURCES:
            has_key = bool(self.key(source.id)) if source.needs_key else True
            listed.append({"id": source.id, "title": source.title, "kinds": list(source.kinds),
                           "needs_key": source.needs_key, "has_key": has_key, "key_help": source.key_help,
                           "browser_only": source.browser_only})
        listed.append({"id": GEMINI_KEY, "title": "Gemini (generation)", "kinds": ["generated"], "needs_key": True,
                       "has_key": bool(self.key(GEMINI_KEY)), "key_help": GEMINI_KEY_HELP, "browser_only": False})
        return listed

    def library(self, editor=None):
        """The asset library: the editor's own when it carries one (the fixture, the self-check), else the core's
        through the api."""
        own = getattr(editor, "asset_library", None) if editor is not None else None
        if own is not None:
            return own
        library = getattr(self.api, "asset_library", None)
        if library is None:
            raise HubError("Cutroom's asset library is not available to extensions in this version "
                           "(api.asset_library is missing).")
        return library

    def playhead(self, editor=None) -> int:
        own = getattr(editor, "playhead_ms", None) if editor is not None else None
        if own is not None:
            return int(own)
        try:
            return int(getattr(self.api, "playhead_ms", 0) or 0)
        except (TypeError, ValueError):
            return 0

    def accent(self) -> str:
        """The Brand Kit's accent colour, "" without a kit."""
        try:
            kit = self.api.brand_kit()
        except (ValueError, AttributeError):
            kit = None
        if not isinstance(kit, dict):
            return ""
        value = str((kit.get("colors") or {}).get("accent") or "")
        return value if _HEX.fullmatch(value) else ""

    def primary(self) -> str:
        try:
            kit = self.api.brand_kit()
        except (ValueError, AttributeError):
            kit = None
        if not isinstance(kit, dict):
            return ""
        value = str((kit.get("colors") or {}).get("primary") or "")
        return value if _HEX.fullmatch(value) else ""

    # -- the content policy -----------------------------------------------------------------------
    def check(self, path) -> dict:
        """The core's content check of a file; "held" and "blocked" delete the file and refuse with a sentence."""
        path = Path(path)
        try:
            verdict = self.api.check_media(str(path))
        except AttributeError as error:
            path.unlink(missing_ok=True)
            raise HubError("Cutroom's content check is not available to extensions in this version "
                           "(api.check_media is missing); the file was not used.") from error
        except ValueError as error:
            path.unlink(missing_ok=True)
            raise HubError(f"The content check of {path.name} failed ({error}); the file was not used.") from error
        if isinstance(verdict, dict):
            status, score = str(verdict.get("status", "")), verdict.get("score", 0.0)
        else:
            status, score = str(getattr(verdict, "status", "")), getattr(verdict, "score", 0.0)
        if status not in ("ok", "confirmed"):
            path.unlink(missing_ok=True)
            word = "held for review" if status == "held" else "blocked"
            raise HubError(f"The content check {word} '{path.name}' (score {float(score or 0):.2f}); it was deleted "
                           "and is not used.")
        return {"status": status, "score": float(score or 0)}

    # -- search --------------------------------------------------------------------------------------
    @staticmethod
    def public(result: dict) -> dict:
        return {key: result.get(key, "" if key not in ("width", "height", "duration_ms") else 0)
                for key in sources.RESULT_KEYS}

    def _remember(self, result: dict) -> None:
        self._results[(str(result.get("source", "")), str(result.get("id", "")))] = dict(result)

    def _library_results(self, library, query: str, kinds: list) -> list[dict]:
        wanted = {LIBRARY_KIND[kind] for kind in kinds if kind in LIBRARY_KIND} if kinds else None
        if kinds and not wanted:
            return []
        results = []
        for entry in library.search(query, kinds=sorted(wanted) if wanted else None) or []:
            if entry.get("type", "asset") != "asset" or entry.get("missing"):
                continue
            try:
                record = library.get(entry["id"])
            except (KeyError, ValueError):
                continue
            results.append(self.library_result(library, record))
        return results

    def library_result(self, library, record: dict) -> dict:
        """A library record in the result shape (thumbnail: the picture's own file for images and icons)."""
        provenance = record.get("provenance") or {}
        name, _terms, use, _title = licence_terms(record)
        kind = HUB_KIND.get(record.get("kind", ""), record.get("kind", ""))
        path = _path_of(library, record)
        thumbnail = str(path) if record.get("kind") in ("image", "icon") and path.is_file() else ""
        return sources.result("library", record["id"], kind, record.get("name", ""),
                              creator=provenance.get("author", ""), licence=name,
                              licence_url=provenance.get("licence_url", "") or LICENCES.get(name, {}).get("url", ""),
                              credit=provenance.get("credit", ""), thumbnail=thumbnail, url=provenance.get("url", ""),
                              use=use, ext=path.suffix.lower())

    def available_sources(self) -> list[str]:
        """The online sources a search uses when none are named: those that need no key or have one."""
        if self.offline:
            return []
        return [source.id for source in sources.SOURCES
                if not source.browser_only and (not source.needs_key or self.key(source.id))]

    def search(self, query, kinds=None, sources_=None, limit: int = 24, *, library=None, **named) -> list[dict]:
        """Results from the library first, then the chosen online sources (default: those whose keys exist), cached
        per query for the session. ``kinds``: a list of photo / video / icon / audio / texture / illustration /
        historical / hdri (empty: every kind). Results carry exactly the contract's keys."""
        chosen = named.pop("sources", sources_)
        if named:
            raise HubError(f"Unknown search option(s): {', '.join(sorted(named))}.")
        query = re.sub(r"\s+", " ", str(query or "")).strip()
        if not query:
            raise HubError("Type what to search for first, for example \"city skyline at night\".")
        if len(query) > 200:
            raise HubError("Search words are at most 200 characters.")
        kinds = [str(kind) for kind in (kinds or []) if str(kind)]
        unknown = [kind for kind in kinds if kind not in sources.KINDS]
        if unknown:
            raise HubError(f"Unknown kind(s) {', '.join(unknown)}; the kinds are {', '.join(sources.KINDS)}.")
        try:
            limit = int(limit)
        except (TypeError, ValueError) as error:
            raise HubError("The limit must be a whole number.") from error
        if not 1 <= limit <= MAX_SEARCH_LIMIT:
            raise HubError(f"The limit must be from 1 to {MAX_SEARCH_LIMIT}.")
        strict = bool(chosen is not None and list(chosen))  # Named sources: their failures are the caller's.
        if not strict:
            chosen = ["library", *self.available_sources()]
        chosen = [str(ident) for ident in chosen]
        results: list[dict] = []
        self.notes = []
        if "library" in chosen:
            results.extend(self._library_results(library or self.library(), query, kinds))
        for ident in chosen:
            if ident == "library":
                continue
            source = sources.by_id(ident)
            if self.offline:
                continue
            wanted = [kind for kind in kinds if kind in source.kinds] if kinds else [source.kinds[0]]
            if kinds and not wanted:
                continue
            for kind in wanted:
                cache_key = (ident, query.casefold(), kind, limit)
                if cache_key not in self._cache:
                    try:
                        found = source.search(self.transport, query, kind, limit, self.key(ident))
                    except HubError as error:
                        if strict:
                            raise
                        self.notes.append(f"{source.title}: {error}")  # One source down never empties a search.
                        continue
                    self._cache[cache_key] = [dict(item) for item in found]
                results.extend(deepcopy(self._cache[cache_key]))
        for item in results:
            self._remember(item)
        return [self.public(item) for item in results]

    def thumbnail(self, result: dict, folder) -> Path:
        """The thumbnail of a result as a file the panel can show: downloaded to ``folder`` and classified first.
        Raises HubError only when the picture must not be shown; a failed download is an OSError (the panel keeps
        the item with its badge card)."""
        url = str(result.get("thumbnail") or "")
        if not url:
            raise OSError("This result has no thumbnail.")
        if not url.startswith(("http://", "https://")):
            path = Path(url)
            if path.is_file():
                return path                         # A library picture: checked when it was added.
            raise OSError(f"The thumbnail {url} does not exist.")
        key = (str(result.get("source", "")), str(result.get("id", "")))
        cached = self._thumbnails.get(key)
        if isinstance(cached, Path) and cached.is_file():
            return cached
        if isinstance(cached, str):
            raise HubError(cached)
        suffix = sources._ext_of(url, ".jpg")
        target = Path(folder) / sources.safe_name(key[0]) / f"{sources.safe_name(key[1])}{suffix}"
        try:
            self.transport.download(url, target, max_bytes=THUMBNAIL_MAX_BYTES)
        except HubError as error:
            raise OSError(str(error)) from error
        try:
            self.check(target)
        except HubError as error:
            self._thumbnails[key] = str(error)
            raise
        self._thumbnails[key] = target
        return target

    def cached_result(self, source: str, ident: str) -> dict | None:
        return self._results.get((str(source), str(ident)))

    # -- downloads and the library -----------------------------------------------------------------------
    def download(self, result: dict) -> Path:
        """A result's file into <data_dir>/downloads/<source>/<id>.<ext>, checked by the content policy."""
        source = sources.by_id(result.get("source", ""))
        ext = str(result.get("ext") or "") or ".bin"
        target = self.work_dir("downloads") / sources.safe_name(source.id) / f"{sources.safe_name(result['id'])}{ext}"
        path = source.download(self.transport, result, target, self.key(source.id))
        self.check(path)
        return Path(path)

    def _library_add(self, library, path, kind: str, name: str, tags, provenance: dict, *, keep: bool = True) -> dict:
        """A file into the library (its own copy); ``keep=False`` deletes the hub's working file afterwards."""
        try:
            record = library.add(path, kind, name=name[:120], tags=list(tags), provenance=provenance)
        except AttributeError as error:
            raise HubError("Cutroom's asset library has no add(): the Asset Hub needs the asset library of "
                           "Extension API v2.1.") from error
        except ValueError as error:
            raise HubError(f"The library refused {Path(path).name}: {error}") from error
        if not keep:
            Path(path).unlink(missing_ok=True)
        return record

    @staticmethod
    def _existing(library, provenance: dict) -> dict | None:
        """The library record of the same item at the same source (an earlier fetch), not derived from another."""
        for record in _records(library):
            own = record.get("provenance") or {}
            if (own.get("source") == provenance["source"] and own.get("source_id") == provenance["source_id"]
                    and provenance["source_id"] and not record.get("derived_from")
                    and _path_of(library, record).is_file()):
                return record
        return None

    def _record_by_path(self, library, path) -> dict | None:
        if not path:
            return None
        wanted = _normalized(path)
        for record in _records(library):
            if _normalized(_path_of(library, record)) == wanted:
                return record
        return None

    def _source_record(self, path: Path, record: dict, kind: str, meta: dict | None = None, name: str = ""):
        """A project Source for a library file: pictures measured here, video and sound probed by the core when it
        is importable, else described from the result's metadata."""
        from project import Source, new_id
        path = Path(path)
        title = (name or record.get("name") or path.stem)[:120]
        if kind == "image":
            width, height = image_size(path)
            return Source(new_id(), str(path), title, "Image", 5000, True, False, width, height, 0.0)
        try:
            from media_engine import probe_media
            probed = probe_media(path)
            probed.name = title
            return probed
        except Exception as error:  # noqa: BLE001 - a missing ffprobe or a core without the probe: metadata instead
            meta = meta or {}
            duration = int(meta.get("duration_ms") or 0)
            if duration <= 0:
                raise HubError(f"{path.name} could not be probed ({str(error)[:120]}) and its length is "
                               "unknown.") from error
            if kind == "video":
                return Source(new_id(), str(path), title, "Video", duration, True, True, int(meta.get("width") or 0),
                              int(meta.get("height") or 0), 30.0)
            return Source(new_id(), str(path), title, "Audio", duration, False, True)

    def _into_project(self, editor, library, record: dict, meta: dict | None = None, name: str = ""):
        """The library asset as a project source (an SVG icon is rasterized through the library's recolour, in the
        Brand Kit's accent or white). Returns (source id, the record the source shows)."""
        kind = record.get("kind", "")
        if kind == "icon":
            colour = self.accent() or "#ffffff"
            try:
                record = library.recolor_icon(record["id"], colour, ICON_PIXELS,
                                              name=f"{record.get('name', 'icon')} {colour}")
            except ValueError as error:
                raise HubError(f"The icon could not be rasterized: {error}") from error
            kind = "image"
        if kind not in ("image", "video", "audio"):
            raise HubError(f"A {kind} asset cannot be placed in a project.")
        source = self._source_record(_path_of(library, record), record, kind, meta, name)
        return editor.add_source(source), record

    def _place(self, editor, source_id: str, start_ms: int) -> str:
        """A clip of the source at ``start_ms`` on the first free video (or audio) track, a new track when none is
        free."""
        project = editor.project
        source = project.source(source_id)
        kind = "Audio" if source.media_type == "Audio" else "Video"
        duration = 5000 if source.media_type == "Image" else max(1, int(source.duration_ms))
        end = start_ms + duration
        chosen = ""
        for track in project.tracks:
            if track.kind != kind or getattr(track, "locked", False):
                continue
            busy = any(clip.track_id == track.id and clip.start_ms < end and clip.end_ms > start_ms
                       for clip in project.clips)
            if not busy:
                chosen = track.id
                break
        if not chosen:
            chosen = editor.add_track(kind)
        return editor.add_clip(source_id, chosen, start_ms=start_ms)

    # -- the panel's calls (through the command layer when they change the project) -------------------------
    def fetch(self, result: dict, to: str = "bin", name: str = "") -> dict:
        """Add to Library / Add to Timeline: ``asset.fetch`` through the command layer (one undo step)."""
        if not isinstance(result, dict) or not result.get("source") or not str(result.get("id", "")):
            raise HubError("Choose a result first.")
        if result.get("source") != "library":
            full = self.cached_result(result["source"], result["id"])
            self._remember({**(full or {}), **{k: v for k, v in result.items() if v not in ("", 0, None)}}
                           if full else result)
        args = {"source": str(result["source"]), "id": str(result["id"]), "to": str(to or "bin")}
        if name:
            args["name"] = str(name)
        return self.api.run_command("asset.fetch", args)

    def generate(self, prompt: str, kind: str = "image", size: str = "16:9", to: str = "bin") -> dict:
        return self.api.run_command("asset.generate", {"prompt": str(prompt or ""), "kind": str(kind or "image"),
                                                       "size": str(size or "16:9"), "to": str(to or "bin")})

    def finish(self, source_id: str, ops, animate: str = "", start_ms=None, duration_ms=None) -> dict:
        args = {"source_id": str(source_id or ""), "ops": [dict(op) for op in (ops or [])],
                "animate": str(animate or "")}
        if start_ms is not None:
            args["start_ms"] = int(start_ms)
        if duration_ms is not None:
            args["duration_ms"] = int(duration_ms)
        return self.api.run_command("asset.finish", args)

    def credits(self, fmt: str = "text") -> str:
        """Copy Credits: the credit lines of the open project as text or markdown (reads the project only)."""
        try:
            project = self.api.project_snapshot()
        except ValueError as error:
            raise HubError(f"No project is open ({error}).") from error
        lines = credits(project, self.library(), always=bool(self.api.settings.get("credits_always", False)))
        return self.format_credits(lines, fmt)

    @staticmethod
    def format_credits(lines: list, fmt: str = "text") -> str:
        fmt = str(fmt or "text")
        if fmt not in ("text", "markdown"):
            raise HubError(f"The credits format is text or markdown, not '{fmt}'.")
        if fmt == "markdown":
            return "\n".join(f"- {line}" for line in lines)
        return "\n".join(lines)

    def capabilities(self) -> dict:
        """What the stored Gemini key allows (asked once per session; none when offline or without a key)."""
        if self._capabilities is None:
            self.check_saved_model()
            if self.offline:
                self._capabilities = {**capabilities(self.transport, ""), "reason": "Offline: placeholder cards only."}
            else:
                self._capabilities = capabilities(self.transport, self.key(GEMINI_KEY), self.today)
        return dict(self._capabilities)

    def check_saved_model(self) -> str:
        """Once per session: when the model saved for the Asset Hub's own task has stopped working, the saved
        choice is replaced by its replacement (model_catalog.current) and the status line says so. The sentence,
        or ""."""
        if self._choice_checked or model_catalog is None:
            return ""
        self._choice_checked = True
        providers = getattr(self.api, "providers", None)
        try:
            choice = dict(providers.choice(TASK) or {}) if providers is not None else {}
        except Exception:  # noqa: BLE001 - no model settings in this host: nothing to check
            return ""
        provider, model = str(choice.get("provider") or ""), str(choice.get("model") or "")
        row = model_catalog.find(model, provider) if provider and model else None
        if not model_catalog.is_retired(row, self.today):
            return ""
        use, words = model_catalog.current(model, self.today, provider)
        if use is not None and use.provider == provider:
            try:
                providers.choose(TASK, provider, use.id, str(choice.get("endpoint") or ""))
            except Exception as error:  # noqa: BLE001 - the host refused: say so, keep going
                words = f"{words} The saved choice could not be changed ({error})."
        else:
            words = f"{words} Choose another model for the Asset Hub in Model Settings."
        show = getattr(self.api, "show_status", None)
        if callable(show):
            show(words)
        return words

    def browser_import(self, path, source: str = "", author: str = "", licence: str = "", url: str = "",
                       name: str = "") -> dict:
        """Import From Browser Download: a file the browser saved (Flaticon and the like) into the library with its
        source, author, licence and the credit the licence asks for ("Icon by <author> on Flaticon")."""
        original = Path(str(path or ""))
        if not original.is_file():
            raise HubError(f"The file {original} does not exist.")
        kind = SUFFIX_KIND.get(original.suffix.lower())
        if kind is None:
            raise HubError(f"{original.name} is not a picture, icon, video or sound file the library takes.")
        source_text = str(source or "").strip()
        known = next((item for item in sources.SOURCES
                      if source_text.lower() in (item.id, item.title.lower())), None) if source_text else None
        licence_name, licence_url = normalize_licence(licence, "") if str(licence or "").strip() else ("", "")
        if not licence_name and known is not None and getattr(known, "LICENCE", ""):
            licence_name = known.LICENCE
            licence_url = LICENCES[licence_name]["url"]
        terms = LICENCES.get(licence_name)
        if terms is None:
            raise HubError(f"The licence '{licence or 'none'}' is not one the Asset Hub knows; use one of "
                           f"{', '.join(sorted(LICENCES))}.")
        author = str(author or "").strip()
        if known is not None and known.credit_template:
            credit = known.credit_template.format(author=author or "the author")
        elif terms["attribution"]:
            credit = sources._credit_cc(name or original.stem, author, licence_name, licence_url)
        else:
            credit = ""
        target = self.work_dir("downloads") / "browser" / f"{int(time.time())}-{sources.safe_name(original.name)}"
        sources.copy_file(original, target)
        self.check(target)
        provenance = {"source": known.title if known is not None else (source_text or "browser download"),
                      "author": author, "license": licence_name, "url": str(url or "").strip(), "credit": credit,
                      "licence_url": licence_url, "source_id": "",
                      "use": "commercial" if terms["commercial"] else "noncommercial"}
        record = self._library_add(self.library(), target, kind, str(name or original.stem),
                                   ["browser-import", kind, *([known.id] if known is not None else [])], provenance,
                                   keep=False)
        return {**record, "credit": credit, "licence": licence_name, "licence_url": licence_url}

    # -- the free-tier notice and text work ------------------------------------------------------------
    def needs_free_tier_notice(self, provider_id: str = "") -> bool:
        """True before the first transcript text goes to a Gemini provider and the notice was never shown."""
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

    def search_terms(self, text: str, *, provider=None, count: int = 6) -> list[str]:
        """B-roll search terms for a transcript or a description, from the app's provider for this extension."""
        text = str(text or "").strip()
        if not text:
            raise HubError("Give the transcript or a description first.")
        if provider is None and self.needs_free_tier_notice():
            raise HubError(f"{FREE_TIER_NOTICE} Confirm the notice once (the panel shows it) before text is sent.")
        provider = provider or self.api.providers.make(TASK)
        schema = {"type": "object", "required": ["terms"],
                  "properties": {"terms": {"type": "array", "items": {"type": "string"}}}}
        prompt = f"Suggest {int(count)} search terms for B-roll that illustrates this:\n\n{text[:6000]}"
        answer = provider.complete_json(TERMS_SYSTEM, prompt, schema)
        terms = answer.get("terms") if isinstance(answer, dict) else answer
        cleaned = [str(term).strip() for term in (terms or []) if str(term).strip()][:max(1, int(count))]
        if not cleaned:
            raise HubError("The model gave no search terms.")
        return cleaned

    # -- the templates -----------------------------------------------------------------------------------
    def ensure_templates(self) -> dict:
        """The three finishing templates saved into the core library (ids kept in settings; re-saved when missing)."""
        ids = dict(self.api.settings.get("template_ids") or {})
        try:
            existing = {str(item.get("id")) for item in self.api.templates.list()}
        except ValueError as error:
            raise HubError(f"The template library could not be listed ({error}).") from error
        saved = {}
        for key, template in load_templates().items():
            if ids.get(key) in existing:
                saved[key] = ids[key]
                continue
            preview = placeholder_card(template["name"].replace("Asset Hub: ", ""), self.primary() or "#2358a8",
                                       (480, 270), self.work_dir("previews") / f"{key}.png", label="Asset Hub")
            try:
                saved[key] = str(self.api.templates.save(deepcopy(template), preview=preview))
            except ValueError as error:
                raise HubError(f"The finishing template '{key}' could not be saved: {error}") from error
        if saved != ids:
            self.api.settings.set("template_ids", saved)
        return saved

    def template_id(self, key: str, store=None) -> str:
        """The library id of a bundled template: in ``store`` (an editor's template library) when given, else in
        the api's, where a missing one is saved again."""
        if key not in TEMPLATE_FILES:
            raise HubError(f"The animation must be one of pop-in, ken-burns, icon-spin, not '{key}'.")
        ids = dict(self.api.settings.get("template_ids") or {})
        try:
            listing = store.list() if store is not None else self.api.templates.list()
        except ValueError as error:
            raise HubError(f"The template library could not be listed ({error}).") from error
        listed = {str(item.get("id")): item for item in listing}
        if ids.get(key) in listed:
            return str(ids[key])
        for ident, item in listed.items():
            if item.get("name") == TEMPLATE_NAMES[key]:
                return ident
        if store is None:
            return self.ensure_templates()[key]
        raise HubError(f"The finishing template '{TEMPLATE_NAMES[key]}' is not in this template library.")

    # -- the command handlers (editor given: the host's, or the fixture's) -----------------------------
    def cmd_search(self, editor, query: str, kinds=None, sources=None, limit: int = 24) -> list:
        return self.search(query, kinds=kinds, sources=sources, limit=limit, library=self.library(editor))

    def cmd_fetch(self, editor, source: str, id: str = "", library_id: str = "", to: str = "bin",  # noqa: A002
                  name: str = "") -> dict:
        to = str(to or "bin")
        if to not in ("bin", "timeline"):
            raise HubError(f"'to' is bin or timeline, not '{to}'.")
        library = self.library(editor)
        meta = None
        if str(source) == "library" or library_id:
            ident = str(library_id or id)
            if not ident:
                raise HubError("Give the library id of the asset to fetch.")
            try:
                record = library.get(ident)
            except (KeyError, ValueError) as error:
                raise HubError(f"No library asset with id {ident} ({error}).") from error
            ok, reason = allowed(record, "video")
            if not ok:
                raise HubError(reason)
        else:
            result = self.cached_result(source, id)
            if result is None:
                raise HubError(f"Search first: asset.fetch takes a result of asset.search of this session "
                               f"({source} {id} is not among them).")
            ok, reason = allowed(result, "video")
            if not ok:
                raise HubError(reason)
            provenance = provenance_of(result)
            record = self._existing(library, provenance)  # Fetched before: the library copy is reused.
            if record is None:
                path = self.download(result)
                kind = LIBRARY_KIND.get(result.get("kind", ""), "image")
                tags = [str(result.get("kind", "")), str(result.get("source", "")), "asset-hub"]
                record = self._library_add(library, path, kind, name or result.get("title", ""), tags, provenance,
                                           keep=False)
            meta = {"width": result.get("width"), "height": result.get("height"),
                    "duration_ms": result.get("duration_ms")}
        name_, terms, use, title = licence_terms(record)
        with _one_step(editor, f"Asset Hub: fetch {record.get('name', '')}"):
            source_id, shown = self._into_project(editor, library, record, meta, name)
            clip_id = self._place(editor, source_id, self.playhead(editor)) if to == "timeline" else ""
        return {"source_id": source_id, "clip_id": clip_id, "library_id": record["id"], "asset_id": shown["id"],
                "name": shown.get("name", ""), "licence": name_,
                "credit": (record.get("provenance") or {}).get("credit", ""), "use": use,
                "notes": allowed(record, "video")[1]}

    def cmd_generate(self, editor, prompt: str, kind: str = "image", size: str = "16:9", to: str = "bin") -> dict:
        prompt = re.sub(r"\s+", " ", str(prompt or "")).strip()
        if not prompt:
            raise HubError("Describe the picture first, for example \"a calm blue card with soft light\".")
        if len(prompt) > MAX_PROMPT:
            raise HubError(f"The prompt is at most {MAX_PROMPT} characters.")
        problem = prompt_problem(prompt)
        if problem:
            raise HubError(problem)
        if str(kind or "image") != "image":
            raise HubError("Only pictures can be generated now (kind \"image\").")
        to = str(to or "bin")
        if to not in ("bin", "timeline"):
            raise HubError(f"'to' is bin or timeline, not '{to}'.")
        width, height, aspect = parse_size(size)
        library = self.library(editor)
        caps = self.capabilities()
        stem = f"{int(time.time())}-{sources.safe_name(prompt[:40]).lower()}"
        folder = self.work_dir("generated")
        placeholder, reason, target = True, caps.get("reason", ""), folder / f"{stem}.png"
        model = caps.get("image_model") or caps.get("imagen_model")
        if caps.get("image"):
            # A paid picture only with the owner's consent and within the open video's budget, checked BEFORE the
            # request (architecture audit, 17 Nov 2026: it went to Gemini with neither). Refused: a placeholder card.
            try:
                counted = self.api.providers.spend("gemini", model or "", unit="image", amount=1, task=TASK)
            except Exception as error:  # noqa: BLE001 - the API's ExtensionError: refused, nothing is sent
                counted, placeholder, reason = None, True, f"{error} A placeholder card was made instead."
            if counted is not None:
                try:
                    data, suffix = _gemini_picture(self.transport, self.key(GEMINI_KEY), caps, prompt, aspect)
                    target = folder / f"{stem}{suffix}"
                    target.write_bytes(data)
                    placeholder, reason = False, ""
                    counted()
                except HubError as error:
                    placeholder, reason = True, f"{error} A placeholder card was made instead."
        if placeholder:
            placeholder_card(prompt, self.primary() or "#2358a8", (width, height), target)
        self.check(target)
        provenance = {"source": "placeholder card" if placeholder else f"Gemini ({model})",
                      "author": "", "license": "Placeholder" if placeholder else "Generated", "url": "", "credit": "",
                      "licence_url": LICENCES["Generated"]["url"] if not placeholder else "", "source_id": "",
                      "use": "commercial"}
        tags = ["generated", "placeholder" if placeholder else "gemini", aspect]
        record = self._library_add(library, target, "image", prompt[:60], tags, provenance, keep=False)
        with _one_step(editor, "Asset Hub: generate"):
            source_id, _shown = self._into_project(editor, library, record)
            clip_id = self._place(editor, source_id, self.playhead(editor)) if to == "timeline" else ""
        return {"library_id": record["id"], "asset_id": record["id"], "source_id": source_id, "clip_id": clip_id,
                "placeholder": placeholder, "reason": reason, "path": str(_path_of(library, record)),
                "prompt": prompt, "size": f"{width}x{height}"}

    def _recolor(self, library, record: dict, color: str) -> dict:
        """A recoloured copy: the core's recolour of the parent SVG when the picture came from an icon, the core's
        recolor_image when it exists, else the hub's own tint over the shape."""
        if not isinstance(color, str) or not _HEX.fullmatch(color):
            raise HubError("A recolour needs a colour as #RRGGBB.")
        parent = None
        if record.get("derived_from"):
            try:
                parent = library.get(record["derived_from"])
            except (KeyError, ValueError):
                parent = None
        name = f"{record.get('name', 'picture')} {color}"
        if parent is not None and parent.get("kind") == "icon":
            width, _height = image_size(_path_of(library, record))
            return library.recolor_icon(parent["id"], color, max(8, min(4096, width)), name=name)
        own = getattr(library, "recolor_image", None)
        if callable(own):
            return own(record["id"], color, name=name)
        out = tint_image(_path_of(library, record), color, 1.0,
                         self.work_dir("work") / f"{record['id']}-{color[1:]}.png")
        return self._library_add(library, out, "image", name, record.get("tags", []),
                                 dict(record.get("provenance") or {}), keep=False)

    def _without_background(self, library, record: dict) -> dict:
        segment = self.segment_image
        if segment is None:
            try:
                import subject_isolation
                segment = getattr(subject_isolation, "segment_image", None)
            except ImportError:
                segment = None
        if segment is None:
            raise HubError("Cutroom's person segmentation for still pictures (subject_isolation.segment_image) is "
                           "not in this version; remove_background needs it.")
        path = _path_of(library, record)
        try:
            mask = segment(path)
        except (RuntimeError, ValueError, OSError) as error:  # MediaError "no person found ..." is a RuntimeError.
            if "no person" in str(error).lower():
                raise HubError(f"No person found in '{record.get('name', '')}'; remove_background keeps only a "
                               f"person ({error}).") from error
            raise HubError(f"The person mask could not be made: {error}") from error
        if mask is None or not mask_has_person(mask):
            raise HubError(f"No person found in '{record.get('name', '')}'; remove_background keeps only a person.")
        out = apply_mask(path, mask, self.work_dir("work") / f"{record['id']}-cutout.png")
        return self._library_add(library, out, "image", f"{record.get('name', 'picture')} cutout",
                                 record.get("tags", []), dict(record.get("provenance") or {}), keep=False)

    def cmd_finish(self, editor, source_id: str, ops=None, animate: str = "", start_ms=None, duration_ms=None) -> dict:
        ops = [dict(op) for op in (ops or []) if isinstance(op, dict)]
        animate = str(animate or "")
        if animate not in ANIMATIONS:
            raise HubError(f"The animation must be one of pop-in, ken-burns, icon-spin (or none), not '{animate}'.")
        if not ops and not animate:
            raise HubError("Choose at least one finishing step (recolor, crop, match_color, remove_background) or an "
                           "animation.")
        library = self.library(editor)
        try:
            source = editor.project.source(str(source_id))
        except (KeyError, ValueError) as error:
            raise HubError(f"Source '{source_id}' is not in the project ({error}).") from error
        record = self._record_by_path(library, source.path)
        if record is None:
            raise HubError(f"'{source.name}' is not a library picture; fetch it through the Asset Hub first.")
        if record.get("kind") != "image":
            raise HubError(f"'{record.get('name', '')}' is a {record.get('kind')}; finishing works on pictures.")
        name, terms, use, title = licence_terms(record)
        ok, reason = allowed(record, "video")
        if not ok:
            raise HubError(reason)
        if ops and terms and terms["no_derivatives"]:
            raise HubError(f"'{title}' is licensed {name} (no derivatives): it may be used unchanged only, so it "
                           "cannot be finished; animate it as it is or choose another asset.")
        if animate and getattr(editor, "template_store", None) is None:
            raise HubError("The template library is not open here, so the animation cannot be inserted.")
        current, steps = record, []
        for op in ops:
            kind = str(op.get("op", ""))
            try:
                if kind == "recolor":
                    color = str(op.get("color") or self.accent() or "#ffffff")
                    current = self._recolor(library, current, color)
                    steps.append(f"recolor {color}")
                elif kind == "crop":
                    aspect = str(op.get("aspect") or "16:9")
                    width, height = image_size(_path_of(library, current))
                    box = centred_crop(width, height, aspect)
                    current = library.derive_image(current["id"], crop=box, name=f"{current.get('name', '')} {aspect}")
                    steps.append(f"crop {aspect}")
                elif kind == "match_color":
                    at_ms = int(op.get("at_ms") if op.get("at_ms") is not None else self.playhead(editor))
                    frame = self.api.render.frame(editor.project.to_dict(), at_ms, self.work_dir("work") / "frame.png")
                    colour = mean_color(frame)
                    out = tint_image(_path_of(library, current), colour, MATCH_AMOUNT,
                                     self.work_dir("work") / f"{current['id']}-match.png")
                    current = self._library_add(library, out, "image", f"{current.get('name', '')} matched",
                                                current.get("tags", []), dict(current.get("provenance") or {}),
                                                keep=False)
                    steps.append(f"match_color {colour} at {at_ms} ms")
                elif kind == "remove_background":
                    current = self._without_background(library, current)
                    steps.append("remove_background")
                else:
                    raise HubError(f"Unknown finishing step '{kind}'; the steps are {', '.join(FINISH_OPS)}.")
            except HubError:
                raise
            except ValueError as error:
                raise HubError(f"The step {kind} failed: {error}") from error
        with _one_step(editor, f"Asset Hub: finish {record.get('name', '')}"):
            if current is record:
                new_source_id = str(source_id)
            else:
                new_source_id = editor.add_source(self._source_record(_path_of(library, current), current, "image"))
            clip_id = ""
            if animate:
                template_id = self.template_id(animate, store=editor.template_store)
                values = {"picture": str(_path_of(library, current))}
                if duration_ms is not None:
                    values["length"] = int(duration_ms)
                start = self.playhead(editor) if start_ms is None else int(start_ms)
                clip_id = editor.insert_template(template_id, values, start_ms=start)
        return {"library_id": current["id"], "asset_id": current["id"], "source_id": new_source_id, "clip_id": clip_id,
                "name": current.get("name", ""), "steps": steps, "animate": animate, "use": use, "licence": name,
                "notes": reason}

    def cmd_credits(self, editor, format: str = "text") -> list:  # noqa: A002
        always = bool(self.api.settings.get("credits_always", False)) if getattr(self.api, "settings", None) else False
        lines = credits(editor.project, self.library(editor), always=always)
        return [f"- {line}" for line in lines] if str(format or "text") == "markdown" else list(lines)

    def command_specs(self) -> list[dict]:
        """The five command-layer commands (api.register_command) with handlers and examples on the fixture."""
        goals = ["graphics", "documentary", "shorts"]
        return [
            {"id": "asset.search", "title": "Search assets",
             "description": "Find free photos, video, icons, sounds and textures: the asset library first, then the "
                            "online sources whose keys exist (Pexels, Unsplash, Pixabay, Openverse, Wikimedia "
                            "Commons, Iconify, Freesound, Poly Haven). Changes nothing.",
             "use_when": "B-roll, an icon, a sound effect or a texture is needed; the results' source and id go to "
                         "asset.fetch.",
             "params": [_param("query", "str", True, "Words to search for."),
                        _param("kinds", "list", False, "photo, video, icon, audio, texture (empty: every kind).", []),
                        _param("sources", "list", False, "Source ids; empty: the library, then the sources with keys.",
                               ["library"]),
                        _param("limit", "int", False, "Results per source (1-200).", 24)],
             "result": "a list of results: source, id, kind, title, creator, licence, licence_url, credit, thumbnail, "
                       "url, width, height, duration_ms, use",
             "reversible": False, "destructive": False, "goals": goals, "handler": self.cmd_search,
             "example": {"fixture": "asset-hub", "args": {"query": "icon", "sources": ["library"]}, "expect": "same"}},
            {"id": "asset.fetch", "title": "Fetch asset",
             "description": "Download a search result (or take a library asset) into the asset library with its "
                            "licence and credit, add it to the Media Bin, and with to=timeline place it at the "
                            "playhead on the first free track. One undo step. Refuses what the licence forbids.",
             "use_when": "A result of asset.search should be used in the project.",
             "params": [_param("source", "str", True, "The result's source id, or library."),
                        _param("id", "str", False, "The result's id at the source (or the library id).", ""),
                        _param("library_id", "str", False, "A library asset id (instead of source + id).", ""),
                        _param("to", "str", False, "bin (the Media Bin) or timeline (at the playhead).", "bin",
                               ["bin", "timeline"]),
                        _param("name", "str", False, "A name for the asset; the title when empty.", "")],
             "result": "source_id (the Media Bin item), clip_id (when placed), library_id, licence, credit, use",
             "reversible": True, "destructive": False, "goals": goals, "handler": self.cmd_fetch,
             "example": {"fixture": "asset-hub", "args": {"source": "library", "id": "@sample_icon", "to": "timeline"},
                         "expect": "change"}},
            {"id": "asset.generate", "title": "Generate picture",
             "description": "Make a picture from a prompt with the Gemini key when it allows images, else a local "
                            "placeholder card (the prompt's words on a Brand Kit colour); into the library and the "
                            "Media Bin, or the timeline. Every picture passes the content check first.",
             "use_when": "No free asset fits and a picture is wanted from a description.",
             "params": [_param("prompt", "str", True, "What the picture shows."),
                        _param("kind", "str", False, "image", "image", ["image"]),
                        _param("size", "str", False, "16:9, 9:16, 1:1 or like 1024x1024.", "16:9"),
                        _param("to", "str", False, "bin or timeline.", "bin", ["bin", "timeline"])],
             "result": "library_id, source_id, clip_id, placeholder (true when no key allows pictures), reason",
             "reversible": True, "destructive": False, "goals": goals, "handler": self.cmd_generate,
             "example": {"fixture": "asset-hub", "args": {"prompt": "a calm blue card", "to": "bin"},
                         "expect": "change"}},
            {"id": "asset.finish", "title": "Finish asset",
             "description": "Finishing steps on a project picture that is a library asset: recolor (#hex; the Brand "
                            "Kit's accent by default), crop (16:9 / 9:16 / 1:1 / 4:5, centred), match_color (toward "
                            "the frame at at_ms), remove_background (a person cut out); then an animation (pop-in, "
                            "ken-burns, icon-spin) inserted at the playhead. A derived library picture; one undo "
                            "step.",
             "use_when": "A fetched or generated picture should take the brand colour, fit the frame, match the "
                         "footage or appear with motion.",
             "params": [_param("source_id", "str", True, "A project source whose file is a library picture."),
                        _param("ops", "list", False, "Steps: {op: recolor, color}, {op: crop, aspect}, "
                                                     "{op: match_color, at_ms}, {op: remove_background}.", []),
                        _param("animate", "str", False, "pop-in, ken-burns, icon-spin or empty.", "",
                               list(ANIMATIONS)),
                        _param("start_ms", "int", False, "Where the animation starts; the playhead when empty.",
                               None),
                        _param("duration_ms", "int", False, "The animation's length; the template's default when "
                                                            "empty.", None)],
             "result": "library_id (the derived picture), source_id, clip_id (when animated), steps",
             "reversible": True, "destructive": False, "goals": goals, "handler": self.cmd_finish,
             "example": {"fixture": "asset-hub",
                         "args": {"source_id": "@sample_icon_source", "ops": [{"op": "recolor", "color": "#ff8800"}],
                                  "animate": "pop-in"}, "expect": "change"}},
            {"id": "asset.credits", "title": "Asset credits",
             "description": "The credit lines the licences of the project's library assets require (one per asset), "
                            "as text or markdown. Changes nothing.",
             "use_when": "The video description or the publishing text needs the credits.",
             "params": [_param("format", "str", False, "text or markdown.", "text", ["text", "markdown"])],
             "result": "a list of credit lines",
             "reversible": False, "destructive": False, "goals": goals, "handler": self.cmd_credits,
             "example": {"fixture": "asset-hub", "args": {"format": "text"}, "expect": "same"}},
        ]

    def register(self) -> None:
        """The fixture and the five commands on the api (Extension API v2.1)."""
        self.api.register_fixture("asset-hub", self.fixture)
        for spec in self.command_specs():
            self.api.register_command(spec)

    # -- the fixture and the self-check --------------------------------------------------------------------
    def fixture_library(self, folder: Path):
        factory = self.fixture_library_factory
        if factory is None:
            import asset_library
            if not hasattr(asset_library.AssetLibrary, "add"):
                raise HubError("Cutroom's asset library has no add(): the Asset Hub needs the asset library of "
                               "Extension API v2.1.")
            factory = asset_library.AssetLibrary
        return factory(folder)

    def fixture_template_store(self, folder: Path):
        """A temporary template library holding the three finishing templates (a drawn preview: no renderer)."""
        from template_format import TemplateStore
        store = TemplateStore(Path(folder) / "templates")
        preview = placeholder_card("preview", "#2358a8", (96, 54), Path(folder) / "preview.png", label="Asset Hub")
        for template in load_templates().values():
            store.save(deepcopy(template), preview=preview)
        return store

    def scratch_editor(self, library, *, template_store=None):
        """The basic command fixture with a library, the playhead at 2 s and (optionally) a template library."""
        from command_fixtures import basic
        editor, refs = basic()
        editor.asset_library = library
        editor.playhead_ms = 2000
        if template_store is not None:
            editor.template_store = template_store
        return editor, refs

    def fixture(self):
        """The command fixture ``asset-hub``: a basic editor, the two CC0 samples in a temporary asset library
        (sample_icon, sample_photo), the rasterized sample icon as a project source (sample_icon_source), the three
        finishing templates in a temporary template library, the playhead at 2 s. No window, no network."""
        from project import Editor
        folder = Path(tempfile.mkdtemp(prefix="cutroom-asset-hub-fixture-"))
        _FIXTURE_DIRS.append(folder)
        library = self.fixture_library(folder)
        icon = self._library_add(library, HERE / "samples" / "sample-icon.svg", "icon", "Asset Hub sample icon",
                                 ["sample", "icon", "bolt"], dict(SAMPLE_PROVENANCE))
        photo = self._library_add(library, HERE / "samples" / "sample-photo.png", "image", "Asset Hub sample photo",
                                  ["sample", "photo", "landscape"], dict(SAMPLE_PROVENANCE))
        raster = library.recolor_icon(icon["id"], "#2358a8", ICON_PIXELS, name="Asset Hub sample icon #2358a8")
        store = self.fixture_template_store(folder)
        editor, refs = self.scratch_editor(library, template_store=store)
        source_id = editor.add_source(self._source_record(_path_of(library, raster), raster, "image"))
        fresh = Editor(editor.project)  # A clean history: the example starts from here.
        fresh.asset_library, fresh.playhead_ms, fresh.template_store = library, 2000, store
        refs.update({"sample_icon": icon["id"], "sample_photo": photo["id"], "sample_icon_source": source_id,
                     "sample_icon_raster": raster["id"]})
        return fresh, refs


SELF_CHECK_PROMPT = "a calm blue card"


def run_self_check(api) -> dict:
    """The Self-Test's install check: search the library for the sample icon, fetch it to the bin, finish it
    (recolour to the kit's accent), generate a placeholder card, list the credits, remove what was added. No network
    (the hub runs offline), no key, no change to the host's project (a scratch editor)."""
    hub = Hub(api)
    hub.offline = True
    added: list[str] = []
    try:
        library = hub.library()
        templates = hub.ensure_templates()
        icon = hub._library_add(library, HERE / "samples" / "sample-icon.svg", "icon", "Asset Hub self-check icon",
                                ["sample", "icon", "self-check"], dict(SAMPLE_PROVENANCE))
        added.append(icon["id"])
        found = hub.search("self-check icon", kinds=["icon"], sources=["library"], library=library)
        if not any(item["id"] == icon["id"] for item in found):
            return {"ok": False, "detail": "The library search did not find the sample icon it had just added."}
        editor, _refs = hub.scratch_editor(library)
        fetched = hub.cmd_fetch(editor, "library", id=icon["id"], to="bin")
        added.append(fetched["asset_id"])
        accent = hub.accent() or "#ffd400"
        finished = hub.cmd_finish(editor, fetched["source_id"], ops=[{"op": "recolor", "color": accent}])
        added.append(finished["library_id"])
        generated = hub.cmd_generate(editor, SELF_CHECK_PROMPT, to="bin")
        added.append(generated["library_id"])
        if not generated["placeholder"]:
            return {"ok": False, "detail": "The offline check made a real picture instead of a placeholder card."}
        lines = hub.cmd_credits(editor, "text")
        shown = len({source.id for source in editor.project.sources})
    except Exception as error:  # noqa: BLE001 - the check reports, it never crashes the Self-Test
        return {"ok": False, "detail": f"{type(error).__name__}: {str(error)[:300]}"}
    finally:
        for ident in reversed(added):
            try:
                library.remove(ident)
            except (ValueError, KeyError, NameError):
                pass
    left = [ident for ident in added if _still_there(library, ident)]
    if left:
        return {"ok": False, "detail": f"{len(left)} library record(s) could not be removed again."}
    detail = (f"searched the library, fetched the sample icon to the bin, recoloured it to {accent}, made a "
              f"placeholder card, listed {len(lines)} credit line(s) ({shown} sources in a scratch project), "
              f"{len(templates)} finishing templates in the library, removed {len(added)} library records")
    return {"ok": True, "detail": detail}


def _still_there(library, ident: str) -> bool:
    try:
        library.get(ident)
    except (KeyError, ValueError):
        return False
    return True


__all__ = ["ANIMATIONS", "FINISH_OPS", "FREE_TIER_NOTICE", "GEMINI_KEY", "Hub", "HubError", "INTENTS", "LICENCES",
           "PROMPT_WORDS", "SAMPLE_PROVENANCE", "TEMPLATE_FILES", "TEMPLATE_NAMES", "VERSION", "allowed", "apply_mask",
           "capabilities", "centred_crop", "credits", "image_size", "licence_terms", "load_templates", "mean_color",
           "offered_credit", "parse_size", "placeholder_card", "prompt_problem", "provenance_of", "run_self_check",
           "tint_image"]
