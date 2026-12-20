"""The logic of the AI Template Studio extension: no Qt, no editor internals.

Everything here talks to Cutroom only through the ``api`` object of Extension API v2 (docs/EXTENSION_API_V2.md).
The template format itself belongs to the core (docs/TEMPLATE_FORMAT_V2.md): its specification text and two finished
examples come through ``api.templates.format_spec()`` and ``api.templates.examples()``; every template is checked by
``api.templates.validate`` before it is shown or saved. A template is data, never code: a file over 2 MB, or one with
a top-level key the format does not know, is refused here before the core sees it.

Ways to make a template (the owner's Continue Build Instructions, section 4):

1. ``Studio.generate``: the format specification, the two examples, the user's description, the sequence's aspect
   and the Brand Kit's roles go to the chosen model provider (``api.providers.make("template-studio")``), whose
   answer is held to a JSON schema of the template's top-level shape, parsed tolerantly and validated; every problem
   goes back to the model for at most ``MAX_ROUNDS`` correction rounds.
2. ``Studio.copy_prompt``: the same prompt as text for a free chatbot; ``Studio.upload`` reads the answer file.
3. Lottie import: deferred by the owner (request 72), a future update.
4. ``selection_template``: the selected clips' composition with parameters declared for each text layer's text,
   colour and font, each shape's colour, each image and the duration.

``Studio.refine`` sends the current template and the user's feedback in words for a whole corrected template;
``Studio.approve`` saves into the core library; ``Studio.preview`` renders the instance's middle frame with
Cutroom's own renderer. ``vision_review`` is the Phase B slot (a vision model looking at the preview): a no-op now.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import time
import uuid

TASK = "template-studio"            # The extension's own model choice, kept by the app's settings.
VISION_TASK = "vision"              # The app's vision model (Model Settings > Vision; Phase B).
VISION_SYSTEM = ("You check a rendered preview of a video title template for problems a viewer would see. Answer "
                 "with JSON only.")
REVIEW_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["problems"],
                 "properties": {"problems": {"type": "array", "maxItems": 6,
                                             "items": {"type": "string", "maxLength": 200}}}}
MAX_ROUNDS = 3                      # Correction rounds after the first answer.
MAX_TEMPLATE_BYTES = 2 * 1024 * 1024
MAX_DESCRIPTION = 4000
ASPECTS = ("16:9", "9:16", "1:1", "4:5")
ASPECT_RATIOS = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5}
PARAMETER_KINDS = ("text", "color", "image", "number", "font", "duration", "repeater")
# The top-level keys of template.json (TEMPLATE_FORMAT_V2.md section 1); anything else is refused: templates are data.
KNOWN_KEYS = frozenset({"format", "version", "id", "name", "use_when", "tags", "aspects", "duration_ms", "parameters",
                        "composition", "variants", "assets", "fonts", "preview", "author", "source", "created",
                        "updated"})
_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_FILLED_SHAPES = ("rectangle", "ellipse", "path")


def _read_version() -> str:
    try:
        return (Path(__file__).with_name("VERSION")).read_text(encoding="utf-8").strip() or "0.1.0"
    except OSError:
        return "0.1.0"


VERSION = _read_version()
AUTHOR = f"Template Studio {VERSION}"

SYSTEM = """You write templates for Cutroom Local, a video editor. A template is DATA in the JSON format the request
specifies: it never contains code, scripts, expressions or file paths outside the template. Rules:
- Answer with one JSON object only: the complete template.json. No commentary, no code fences, no keys the format
  does not define.
- Follow the format specification exactly: key names, parameter kinds, target properties and limits.
- Author the composition for the first listed aspect, with the sequence's width and height; every parameter target
  names a layer that exists in the composition by its source name, and those names are unique.
- Declare a brand_role on the parameters a Brand Kit should fill (colours, fonts, the logo) so the template takes
  the project's branding when it is inserted.
- When problems are reported, return the WHOLE corrected template, every problem fixed."""

ANSWER_RULES = """Answer with one JSON file only: the complete template.json as described above, starting with { and
ending with }, no commentary and no code fences. Save the answer as a .json file; it is uploaded into Cutroom's
Template Studio with "Upload Answer", checked there and shown as a preview before it is saved."""


class StudioError(ValueError):
    """A problem safe to show the user."""


@dataclass
class Result:
    """What one generation, refinement, upload or selection produced."""
    template: dict
    problems: list = field(default_factory=list)   # [] when the template passed every check
    rounds: int = 0                                 # correction rounds after the first answer
    log: list = field(default_factory=list)         # one line per step, for the panel's log box
    preview: Path | None = None                     # the rendered preview picture, when one was made
    assets: dict = field(default_factory=dict)      # {file name: Path} images the template brings along
    remarks: list = field(default_factory=list)     # the fixed-rule self-check's sentences (layout_review)

    @property
    def ok(self) -> bool:
        return not self.problems


# ----------------------------------------------------------------------------- helpers without the api
def aspect_of(width, height) -> str:
    """The nearest of the format's aspects for a picture size."""
    try:
        ratio = float(width) / float(height)
    except (TypeError, ValueError, ZeroDivisionError):
        return "16:9"
    return min(ASPECT_RATIOS, key=lambda name: abs(ASPECT_RATIOS[name] - ratio))


def project_size(project) -> tuple[int, int]:
    """(width, height) of a project snapshot: the Project object or its plain dict."""
    if project is None:
        return 1920, 1080
    if isinstance(project, dict):
        width, height = project.get("width", 1920), project.get("height", 1080)
    else:
        width, height = getattr(project, "width", 1920), getattr(project, "height", 1080)
    try:
        return int(width), int(height)
    except (TypeError, ValueError):
        return 1920, 1080


def brand_roles_text(kit) -> str:
    """The Brand Kit's roles in words the model can use (values are examples; the kit fills them at insert)."""
    if not isinstance(kit, dict) or not kit:
        return ("The project has no Brand Kit. Choose colours and fonts yourself, and still declare brand_role on "
                "the parameters a kit would fill (accent, primary, background, text; heading, body; logo).")
    lines = [f"The project's Brand Kit '{kit.get('name', '')}' fills parameters that declare a brand_role when the "
             "template is inserted. Its roles:"]
    for role, value in (kit.get("colors") or {}).items():
        lines.append(f"- colour role {role}: {value}")
    for role, font in (kit.get("fonts") or {}).items():
        family = font.get("family", "") if isinstance(font, dict) else str(font or "")
        lines.append(f"- font role {role}: {family or 'not set'}")
    logos = kit.get("logos") or {}
    present = [role for role, record in logos.items() if record]
    lines.append(f"- logo roles with a picture: {', '.join(present) if present else 'none (declare brand_role logo on an image parameter anyway)'}")
    return "\n".join(lines)


def template_schema() -> dict:
    """The answer's JSON schema: the template's top-level shape. The composition and the parameters' details are
    checked afterwards by the core's validator, whose problem list goes back to the model."""
    return {"type": "object", "additionalProperties": False,
            "required": ["format", "version", "name", "use_when", "tags", "aspects", "duration_ms", "parameters",
                         "composition"],
            "properties": {
                "format": {"type": "string", "enum": ["cutroom-template"]},
                "version": {"type": "integer", "enum": [2]},
                "name": {"type": "string"},
                "use_when": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "aspects": {"type": "array", "items": {"type": "string", "enum": list(ASPECTS)}},
                "duration_ms": {"type": "integer"},
                "parameters": {"type": "array", "items": {
                    "type": "object", "required": ["key", "kind", "label"],
                    "properties": {"key": {"type": "string"},
                                   "kind": {"type": "string", "enum": list(PARAMETER_KINDS)},
                                   "label": {"type": "string"}}}},
                "composition": {"type": "object"},
                "variants": {"type": "object"},
            }}


def _example_text(index: int, example: dict) -> str:
    name = example.get("name", f"example {index}") if isinstance(example, dict) else f"example {index}"
    return f"=== Example {index}: {name} ===\n{json.dumps(example, ensure_ascii=False, indent=1)}"


def generation_prompt(spec: str, examples: list, description: str, *, aspect: str = "16:9",
                      size: tuple[int, int] = (1920, 1080), kit: dict | None = None) -> str:
    """The prompt a model gets: the format specification, the two examples, the sequence and the description."""
    parts = ["=== The template format (follow it exactly) ===", str(spec or "").strip(), ""]
    for index, example in enumerate(list(examples or [])[:2], start=1):
        parts += [_example_text(index, example), ""]
    parts += ["=== The sequence this template is for ===",
              f"Aspect {aspect}, {size[0]}x{size[1]} pixels: author the composition at this size and list this "
              f"aspect first in \"aspects\".",
              brand_roles_text(kit), "",
              "=== What to make ===", str(description or "").strip()]
    return "\n".join(parts)


def copy_prompt_text(spec: str, examples: list, description: str, *, aspect: str = "16:9",
                     size: tuple[int, int] = (1920, 1080), kit: dict | None = None) -> str:
    """Copy Prompt: the generation prompt plus the answer rules, for ChatGPT, Claude, Gemini or any chatbot."""
    base = generation_prompt(spec, examples, description, aspect=aspect, size=size, kit=kit)
    return f"{SYSTEM}\n\n{base}\n\n=== How to answer ===\n{ANSWER_RULES}"


def correction_prompt(base: str, template: dict, problems: list) -> str:
    report = "\n".join(f"- {problem}" for problem in problems)
    previous = json.dumps(template, ensure_ascii=False)
    return (f"{base}\n\nYour previous template:\n{previous}\n\nCutroom found these problems when it checked it:\n"
            f"{report}\nReturn the whole corrected template with every problem fixed.")


def refine_prompt(base: str, template: dict, feedback: str) -> str:
    previous = json.dumps(template, ensure_ascii=False)
    return (f"{base}\n\nThe current template:\n{previous}\n\nThe user looked at its preview and asks for this change:\n"
            f"{str(feedback).strip()}\nReturn the whole corrected template with the change made and everything else "
            "kept.")


def json_object_in(text: str) -> dict:
    """The JSON object in a model's or a file's text; a code fence or words around it are tolerated."""
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise StudioError("The answer is not a JSON object.")
    try:
        value = json.loads(text[start:end + 1])
    except ValueError as error:
        raise StudioError(f"The answer's JSON could not be read ({error}).") from error
    if not isinstance(value, dict):
        raise StudioError("The answer is not a JSON object.")
    return value


def parse_answer(answer) -> dict:
    """The template in an answer, however the model wrapped it: text with a code fence, {"template": {...}},
    fields given as JSON text, a version or duration as text, tags as one comma-separated string."""
    if isinstance(answer, bytes):
        answer = answer.decode("utf-8", "replace")
    if isinstance(answer, str):
        answer = json_object_in(answer)
    if not isinstance(answer, dict):
        raise StudioError("The answer is not a JSON object.")
    template = dict(answer)
    for wrapper in ("template", "template_json"):
        inner = template.get(wrapper)
        if "format" not in template and inner is not None and (len(template) == 1 or wrapper in template):
            template = json_object_in(inner) if isinstance(inner, str) else dict(inner) if isinstance(inner, dict) else template
            break
    for key in ("composition", "parameters", "variants", "tags", "aspects", "assets", "fonts"):
        text_key = f"{key}_json"
        if text_key in template and key not in template:
            template[key] = template.pop(text_key)
        value = template.get(key)
        if isinstance(value, str) and key in ("composition", "parameters", "variants", "assets", "fonts"):
            try:
                template[key] = json.loads(value)
            except ValueError:
                pass  # The validator reports it.
        elif isinstance(value, str) and key in ("tags", "aspects"):
            template[key] = [part.strip() for part in value.split(",") if part.strip()]
    for key in ("version", "duration_ms"):
        value = template.get(key)
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            template[key] = int(value.strip())
        elif isinstance(value, float) and value.is_integer():
            template[key] = int(value)
    return template


def own_problems(template) -> list:
    """The extension's own gate before the core's validator: a template is data, small, with known keys only."""
    if not isinstance(template, dict):
        return ["The template is not a JSON object."]
    problems = []
    unknown = sorted(str(key) for key in template if key not in KNOWN_KEYS)
    if unknown:
        problems.append("Unknown top-level keys (a template is data; only the keys of the format are allowed): "
                        + ", ".join(unknown))
    try:
        size = len(json.dumps(template, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError) as error:
        return problems + [f"The template cannot be written as JSON ({error})."]
    if size > MAX_TEMPLATE_BYTES:
        problems.append(f"The template is {size / 1024 / 1024:.1f} MB; template.json may be at most 2 MB.")
    return problems


def defaults_of(template: dict) -> dict:
    """{key: default} from the declared parameters (repeaters: their default item list)."""
    values = {}
    for parameter in template.get("parameters", []) if isinstance(template, dict) else []:
        if isinstance(parameter, dict) and isinstance(parameter.get("key"), str) and "default" in parameter:
            values[parameter["key"]] = deepcopy(parameter["default"])
    return values


def _stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


# ----------------------------------------------------------------------------- the fixed-rule self-check
# Plan v2 B6 (section 6.5 row 10): what a viewer would see wrong in a template, measured from its data, so the
# check works without a vision model. Each remark is one sentence the model's Refine can act on.
SAFE_MARGIN = 0.05            # Text keeps this share of the frame from every edge (the title-safe area).
MIN_TEXT_PX_1080 = 28         # Text at least this many pixels at 1080p (scaled with the frame).
MIN_CONTRAST = 4.5            # WCAG AA for text against its box or the shape behind it.
MAX_OVERLAP = 0.10            # Two texts shown together may share at most this much of the smaller box.
_TEXT_PROPERTIES = ("text", "color", "font_family", "font_size", "background", "x", "y", "width", "height")


def _hex_rgb(value):
    text = str(value or "").strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) not in (6, 8) or any(ch not in "0123456789abcdefABCDEF" for ch in text):
        return None
    return tuple(int(text[index:index + 2], 16) for index in (0, 2, 4))


def _luminance(rgb) -> float:
    def channel(value):
        value = value / 255.0
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    red, green, blue = (channel(value) for value in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first, second) -> float | None:
    """The WCAG contrast ratio of two #rrggbb colours (None when one is not a colour)."""
    one, two = _hex_rgb(first), _hex_rgb(second)
    if one is None or two is None:
        return None
    light, dark = sorted((_luminance(one), _luminance(two)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _number(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _layers(template: dict, values: dict | None = None) -> list[dict]:
    """The composition's graphic layers bottom first: {"name", "graphic" (with the values filled in), "start",
    "end", "order"}; the parameters' defaults (or ``values``) are put into the layers they target."""
    inner = template.get("composition") if isinstance(template, dict) else None
    if not isinstance(inner, dict):
        return []
    filled = dict(defaults_of(template), **(values or {}))
    sources = {}
    for source in inner.get("sources", []) if isinstance(inner.get("sources"), list) else []:
        if isinstance(source, dict) and isinstance(source.get("graphic"), dict):
            sources[source.get("id")] = (str(source.get("name") or "Layer"), deepcopy(source["graphic"]))
    for parameter in template.get("parameters", []) if isinstance(template.get("parameters"), list) else []:
        if not isinstance(parameter, dict) or parameter.get("key") not in filled:
            continue
        for target in parameter.get("targets", []) if isinstance(parameter.get("targets"), list) else []:
            if not isinstance(target, dict) or target.get("property") not in _TEXT_PROPERTIES:
                continue
            for name, graphic in sources.values():
                if name == target.get("layer"):
                    graphic[target["property"]] = filled[parameter["key"]]
    order = {track.get("id"): index for index, track in enumerate(inner.get("tracks", []))
             if isinstance(track, dict)}
    layers = []
    for clip in inner.get("clips", []) if isinstance(inner.get("clips"), list) else []:
        if not isinstance(clip, dict) or clip.get("is_group") or clip.get("source_id") not in sources:
            continue
        name, graphic = sources[clip["source_id"]]
        start = int(_number(clip.get("start_ms")))
        layers.append({"name": name, "graphic": graphic, "start": start,
                       "end": start + int(_number(clip.get("duration_ms"))),
                       "order": (order.get(clip.get("track_id"), 0), start)})
    return sorted(layers, key=lambda layer: layer["order"])


def _box(graphic) -> tuple[float, float, float, float]:
    return (_number(graphic.get("x")), _number(graphic.get("y")), max(0.0, _number(graphic.get("width"))),
            max(0.0, _number(graphic.get("height"))))


def _shared(first, second) -> float:
    width = min(first[0] + first[2], second[0] + second[2]) - max(first[0], second[0])
    height = min(first[1] + first[3], second[1] + second[3]) - max(first[1], second[1])
    return width * height if width > 0 and height > 0 else 0.0


def layout_review(template, values: dict | None = None, *, fonts=None) -> list[str]:
    """The template's fixed-rule self-check (no model): text inside the picture and its 5 % safe area, at least
    28 px at 1080p, 4.5:1 contrast with its box or the shape right behind it, no two texts covering each other,
    no empty text, and (when ``fonts`` - the installed families - is given) fonts this PC has. One sentence each."""
    if not isinstance(template, dict) or not isinstance(template.get("composition"), dict):
        return []
    width, height = project_size(template["composition"])
    margin_x, margin_y = width * SAFE_MARGIN, height * SAFE_MARGIN
    installed = {str(name).casefold() for name in fonts} if fonts else None
    layers = _layers(template, values)
    remarks = []
    texts = [layer for layer in layers if layer["graphic"].get("kind") == "text"]
    for layer in layers:
        name, graphic = layer["name"], layer["graphic"]
        x, y, w, h = _box(graphic)
        if w <= 0 or h <= 0 or x >= width or y >= height or x + w <= 0 or y + h <= 0:
            remarks.append(f"Layer '{name}' is outside the picture; move it inside the {width} x {height} frame.")
            continue
        if graphic.get("kind") != "text":
            continue
        if not str(graphic.get("text", "")).strip():
            remarks.append(f"Text layer '{name}' has no words; give it its text or remove it.")
        if (x < margin_x - 0.5 or y < margin_y - 0.5 or x + w > width - margin_x + 0.5
                or y + h > height - margin_y + 0.5):
            remarks.append(f"Text layer '{name}' reaches into the edge margin; keep it {round(margin_x)} px from the "
                           f"left and right and {round(margin_y)} px from the top and bottom (the title-safe area).")
        size = _number(graphic.get("font_size"), 0) * 1080.0 / max(1, height)
        if 0 < size < MIN_TEXT_PX_1080 - 0.5:
            remarks.append(f"Text layer '{name}' is {size:.0f} px at 1080p; make it at least {MIN_TEXT_PX_1080} px so "
                           "it reads on a phone.")
        behind, how = graphic.get("background"), "its box"
        if not _hex_rgb(behind):
            behind, how = None, ""
            for other in reversed([item for item in layers if item["order"] < layer["order"]]):
                shape = other["graphic"]
                if shape.get("kind") in _FILLED_SHAPES and shape.get("fill_enabled", True) \
                        and other["start"] < layer["end"] and layer["start"] < other["end"] \
                        and _shared(_box(shape), (x, y, w, h)) >= 0.9 * w * h:
                    behind, how = shape.get("color"), f"the shape '{other['name']}' behind it"
                    break
        ratio = contrast(graphic.get("color"), behind) if behind else None
        if ratio is not None and ratio < MIN_CONTRAST:
            remarks.append(f"Text layer '{name}' has {ratio:.1f}:1 contrast with {how}; at least {MIN_CONTRAST:g}:1 "
                           "is needed - change its colour or the colour behind it.")
        family = str(graphic.get("font_family") or "").strip()
        if installed is not None and family and family.casefold() not in installed:
            remarks.append(f"Text layer '{name}' uses the font '{family}', which is not installed on this PC; use "
                           "an installed font or bundle it with the template.")
    for index, first in enumerate(texts):
        for second in texts[index + 1:]:
            if not (first["start"] < second["end"] and second["start"] < first["end"]):
                continue
            one, two = _box(first["graphic"]), _box(second["graphic"])
            smaller = min(one[2] * one[3], two[2] * two[3])
            if smaller > 0 and _shared(one, two) > MAX_OVERLAP * smaller:
                remarks.append(f"Text layers '{first['name']}' and '{second['name']}' cover each other; move one "
                               "of them.")
    return remarks


def installed_fonts():
    """The font families this PC has (Qt's font database), or None when Qt cannot say."""
    try:
        from PySide6.QtGui import QFontDatabase
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return None
    if QApplication.instance() is None:
        return None
    try:
        return list(QFontDatabase.families())
    except Exception:  # noqa: BLE001 - a missing font list only skips the font remark
        return None


# ----------------------------------------------------------------------------- Save Selection as Template
def _parameter_key(name: str, suffix: str, used: set) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", str(name or "layer").lower()).strip("_")[:24] or "layer"
    if not base[0].isalpha():
        base = "layer_" + base
    key = f"{base}_{suffix}" if suffix else base
    key = key[:32]
    candidate, counter = key, 2
    while candidate in used or not _KEY.fullmatch(candidate):
        tail = f"_{counter}"
        candidate = key[:32 - len(tail)] + tail
        counter += 1
    used.add(candidate)
    return candidate


def _unique_layer_names(inner: dict) -> None:
    """Targets name layers by source name, so two layers may not share one: the later ones get a number."""
    seen = {}
    for source in inner.get("sources", []):
        name = str(source.get("name") or "Layer").strip() or "Layer"
        count = seen.get(name, 0) + 1
        seen[name] = count
        source["name"] = name if count == 1 else f"{name} {count}"


def _composition_from_clips(data: dict, selected: list, name: str) -> dict:
    """An inner project holding the selected clips (and the children of selected groups) moved to start at 0,
    as the editor's own Nest / Save as Motion Title does, built from the project's plain dict."""
    clips = data.get("clips", [])
    chosen = {clip["id"] for clip in selected}
    changed = True
    while changed:  # Children of selected groups come along, however deep.
        changed = False
        for clip in clips:
            if clip["id"] not in chosen and clip.get("parent_id") in chosen:
                chosen.add(clip["id"])
                changed = True
    members = [deepcopy(clip) for clip in clips if clip["id"] in chosen]
    origin = min(int(clip["start_ms"]) for clip in selected)
    tops = {clip["id"] for clip in selected}
    for clip in members:
        clip["start_ms"] = int(clip["start_ms"]) - origin
        if clip["id"] in tops:
            clip["parent_id"] = ""
    used = {clip["source_id"] for clip in members}
    inner = deepcopy(data)
    inner.update({"id": uuid.uuid4().hex, "name": name, "sources": [s for s in inner.get("sources", []) if s["id"] in used],
                  "clips": members, "markers": [], "other_sequences": {}, "sequence_order": [], "auto_edit_plan": None,
                  "timeline_in_ms": 0, "timeline_out_ms": None, "brand_kit": {}})
    return inner


def _declare_parameters(inner: dict) -> tuple[list, dict]:
    """Parameters for the composition's layers, bottom layer first: each text layer's text, colour and font, each
    filled shape's colour, each image (bundled as an asset when its file exists), and the duration."""
    order = {track["id"]: index for index, track in enumerate(inner.get("tracks", []))}
    sources = {source["id"]: source for source in inner.get("sources", [])}
    clips = sorted((c for c in inner.get("clips", []) if not c.get("is_group")),
                   key=lambda c: (order.get(c.get("track_id"), 0), c.get("start_ms", 0)))
    parameters, assets, used, seen = [], {}, set(), set()
    for clip in clips:
        source = sources.get(clip.get("source_id"))
        if source is None or source["id"] in seen:
            continue
        seen.add(source["id"])
        layer = source.get("name") or "Layer"
        graphic = source.get("graphic") if isinstance(source.get("graphic"), dict) else None
        if source.get("media_type") == "Graphic" and graphic:
            kind = graphic.get("kind")
            if kind == "text":
                parameters.append({"key": _parameter_key(layer, "text", used), "kind": "text", "label": f"{layer} text",
                                   "default": str(graphic.get("text", "")), "max_length": 400,
                                   "targets": [{"layer": layer, "property": "text"}]})
                parameters.append({"key": _parameter_key(layer, "color", used), "kind": "color",
                                   "label": f"{layer} colour", "default": str(graphic.get("color", "#ffffff")),
                                   "brand_role": "text", "targets": [{"layer": layer, "property": "color"}]})
                parameters.append({"key": _parameter_key(layer, "font", used), "kind": "font", "label": f"{layer} font",
                                   "default": str(graphic.get("font_family", "Segoe UI")), "brand_role": "heading",
                                   "targets": [{"layer": layer, "property": "font_family"}]})
            elif kind in _FILLED_SHAPES and graphic.get("fill_enabled", True):
                parameters.append({"key": _parameter_key(layer, "color", used), "kind": "color",
                                   "label": f"{layer} colour", "default": str(graphic.get("color", "#ffffff")),
                                   "brand_role": "accent", "targets": [{"layer": layer, "property": "color"}]})
        elif source.get("media_type") == "Image":
            path = Path(str(source.get("path") or ""))
            default = ""
            if path.is_file():
                file_name = path.name
                counter = 2
                while file_name in assets and assets[file_name] != path:
                    file_name = f"{path.stem}-{counter}{path.suffix}"
                    counter += 1
                assets[file_name] = path
                default = file_name
            parameters.append({"key": _parameter_key(layer, "", used), "kind": "image", "label": layer,
                               "default": default, "brand_role": "logo", "targets": [{"layer": layer, "property": "path"}]})
    duration = max((int(c.get("start_ms", 0)) + int(c.get("duration_ms", 0)) for c in inner.get("clips", [])), default=0)
    parameters.append({"key": _parameter_key("length", "", used), "kind": "duration", "label": "Duration",
                       "default": max(500, min(600000, duration)), "min": 500, "max": 600000})
    return parameters, assets


def selection_template(project, clip_ids, *, name: str = "", use_when: str = "") -> tuple[dict, dict]:
    """Save Selection as Template: the selected clips' composition with its parameters declared.

    One selected composition clip (a nested layer group, a motion title or a template instance) gives its inner
    project; any other selection is nested as the editor's own Nest does. Returns (template, assets) where assets
    maps the bundled image file names to their paths on this PC."""
    if project is None:
        raise StudioError("Open a project first.")
    data = project.to_dict() if hasattr(project, "to_dict") else deepcopy(project)
    if not isinstance(data, dict):
        raise StudioError("The project snapshot is not readable.")
    ids = [str(ident) for ident in dict.fromkeys(clip_ids or [])]
    clips = {clip["id"]: clip for clip in data.get("clips", [])}
    selected = [clips[ident] for ident in ids if ident in clips]
    if not selected:
        raise StudioError("Select one or more clips on the timeline first.")
    sources = {source["id"]: source for source in data.get("sources", [])}
    name = (name or "").strip() or f"Template {time.strftime('%H:%M')}"
    inner = None
    if len(selected) == 1:
        source = sources.get(selected[0].get("source_id"), {})
        graphic = source.get("graphic") if isinstance(source.get("graphic"), dict) else None
        if graphic and graphic.get("kind") == "composition" and isinstance(graphic.get("composition"), dict):
            inner = deepcopy(graphic["composition"])
            inner["name"] = name
    if inner is None:
        inner = _composition_from_clips(data, selected, name)
    _unique_layer_names(inner)
    parameters, assets = _declare_parameters(inner)
    width, height = project_size(inner)
    duration = parameters[-1]["default"]
    stamp = _stamp()
    template = {"format": "cutroom-template", "version": 2, "name": name[:80],
                "use_when": (use_when or "").strip()[:400] or f"{name}: saved from the sequence; its texts, colours, "
                "pictures and length are the parameters.",
                "tags": ["selection"], "aspects": [aspect_of(width, height)], "duration_ms": duration,
                "parameters": parameters, "composition": inner, "author": AUTHOR, "source": "selection",
                "created": stamp, "updated": stamp}
    return template, assets


# ----------------------------------------------------------------------------- the studio
class ExampleProvider:
    """A scripted provider answering with a built-in example: the Self-Test's stand-in when no model is configured."""

    id = "built-in example"
    model = ""

    def __init__(self, template: dict):
        self.template = deepcopy(template)
        self.calls = 0

    def complete_json(self, system, prompt, schema):
        self.calls += 1
        return deepcopy(self.template)


class Studio:
    """The extension's work on top of the api object; the panel calls this, the tests drive it with a stand-in api."""

    def __init__(self, api):
        self.api = api
        self._spec = None
        self._examples = None

    # -- the format, from the core ------------------------------------------------------
    def spec(self) -> str:
        if self._spec is None:
            self._spec = str(self.api.templates.format_spec())
        return self._spec

    def examples(self) -> list:
        if self._examples is None:
            self._examples = [deepcopy(e) for e in self.api.templates.examples()]
        return deepcopy(self._examples)

    def context(self, project=None) -> tuple[str, tuple[int, int], dict | None]:
        """(aspect, size, brand kit) of the open sequence; sensible values when there is no project."""
        if project is None:
            try:
                project = self.api.project_snapshot()
            except ValueError:
                project = None
        size = project_size(project)
        try:
            kit = self.api.brand_kit()
        except ValueError:
            kit = None
        return aspect_of(*size), size, kit if isinstance(kit, dict) else None

    def base_prompt(self, description: str, project=None) -> str:
        aspect, size, kit = self.context(project)
        return generation_prompt(self.spec(), self.examples(), description, aspect=aspect, size=size, kit=kit)

    def copy_prompt(self, description: str, project=None) -> str:
        """Copy Prompt: the specification, both examples, the description and the answer rules, as one text."""
        aspect, size, kit = self.context(project)
        return copy_prompt_text(self.spec(), self.examples(), description, aspect=aspect, size=size, kit=kit)

    # -- checks ---------------------------------------------------------------------------
    def problems(self, template) -> list:
        """Every problem as one list: the extension's own gate, then the core's validator."""
        problems = own_problems(template)
        if problems and not isinstance(template, dict):
            return problems
        try:
            more = self.api.templates.validate(template)
        except ValueError as error:
            more = [str(error)]
        return problems + [str(item) for item in (more or [])]

    def provider(self):
        """The provider of the extension's own model choice (the app asks consent for a paid one)."""
        return self.api.providers.make(TASK)

    # -- generation and refinement ------------------------------------------------------------
    def generate(self, description: str, *, provider=None, progress=None, cancel=None, project=None) -> Result:
        """Ask the model for a template and send every problem back, at most MAX_ROUNDS times."""
        description = (description or "").strip()
        if not description:
            raise StudioError("Describe the template first, for example \"three numbered steps on a line\".")
        if len(description) > MAX_DESCRIPTION:
            raise StudioError(f"The description is too long ({len(description)} characters; at most {MAX_DESCRIPTION}).")
        base = self.base_prompt(description, project)
        return self._rounds(base, base, provider, progress, cancel, "Asking the model for a template...")

    def refine(self, template: dict, feedback: str, *, description: str = "", provider=None, progress=None,
               cancel=None, project=None) -> Result:
        """The previous template plus the user's feedback in words -> the whole corrected template."""
        feedback = (feedback or "").strip()
        if not feedback:
            raise StudioError("Say what to change, for example \"make the title bigger and blue\".")
        if not isinstance(template, dict):
            raise StudioError("Generate or upload a template first.")
        base = self.base_prompt(description or template.get("use_when", "") or template.get("name", ""), project)
        request = refine_prompt(base, template, feedback)
        return self._rounds(base, request, provider, progress, cancel, "Asking the model for the change...")

    def _rounds(self, base, request, provider, progress, cancel, first_message) -> Result:
        provider = provider or self.provider()
        schema = template_schema()
        rounds, log = 0, []
        template, problems = {}, ["No answer."]
        while True:
            if cancel is not None and getattr(cancel, "is_set", lambda: False)():
                raise StudioError("Cancelled.")
            if progress:
                progress(first_message if rounds == 0 else f"Correcting the template (round {rounds} of {MAX_ROUNDS})...")
            answer = provider.complete_json(SYSTEM, request, schema)
            template = parse_answer(answer)
            problems = self.problems(template)
            label = "First answer" if rounds == 0 else f"Round {rounds}"
            log.append(f"{label}: {'valid' if not problems else f'{len(problems)} problem(s)'}")
            log.extend(f"  - {problem}" for problem in problems)
            if not problems or rounds >= MAX_ROUNDS:
                break
            rounds += 1
            request = correction_prompt(base, template, problems)
        if problems:
            log.append(f"Gave up after {MAX_ROUNDS} correction rounds; fix the problems with Refine or upload a file.")
        return Result(template, problems, rounds, log)

    # -- upload ---------------------------------------------------------------------------------
    def upload(self, path) -> Result:
        """Upload Answer: a .json file from a chatbot, checked like a model's answer."""
        path = Path(path)
        try:
            size = path.stat().st_size
        except OSError as error:
            raise StudioError(f"The file could not be read ({error}).") from error
        if size > MAX_TEMPLATE_BYTES:
            return Result({}, [f"The file is {size / 1024 / 1024:.1f} MB; template.json may be at most 2 MB."],
                          log=[f"Refused {path.name}: too large."])
        try:
            template = parse_answer(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError) as error:
            raise StudioError(f"The file could not be read ({error}).") from error
        except StudioError as error:
            return Result({}, [str(error)], log=[f"{path.name}: {error}"])
        problems = self.problems(template)
        log = [f"{path.name}: {'valid' if not problems else f'{len(problems)} problem(s)'}"]
        log.extend(f"  - {problem}" for problem in problems)
        return Result(template, problems, log=log)

    # -- selection ------------------------------------------------------------------------------
    def from_selection(self, project, clip_ids, *, name: str = "", use_when: str = "") -> Result:
        template, assets = selection_template(project, clip_ids, name=name, use_when=use_when)
        problems = self.problems(template)
        log = [f"Saved the selection as '{template['name']}' with {len(template['parameters'])} parameter(s): "
               + ", ".join(p["key"] for p in template["parameters"])]
        log.extend(f"  - {problem}" for problem in problems)
        return Result(template, problems, log=log, assets=assets)

    # -- preview --------------------------------------------------------------------------------
    def preview(self, template: dict, out_png, *, at_ms=None, height: int = 270, values=None) -> Path:
        """The middle frame of an instance with the default values, rendered by Cutroom's own renderer."""
        values = dict(defaults_of(template), **(values or {}))
        aspects = template.get("aspects") or [""]
        inner = self.api.templates.instantiate(template, values, aspects[0] if isinstance(aspects, list) else "")
        if at_ms is None:
            try:
                at_ms = int(template.get("duration_ms", 0)) // 2
            except (TypeError, ValueError):
                at_ms = 0
        out_png = Path(out_png)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        return Path(self.api.render.frame(inner, at_ms, out_png, height))

    def layout_review(self, template: dict, values: dict | None = None) -> list:
        """The fixed-rule self-check (layout_review) with this PC's fonts: works without a vision model."""
        return layout_review(template, values, fonts=installed_fonts())

    def vision_provider(self):
        """The app's vision model (Model Settings > Vision), made on the UI thread so a paid one's notice before
        frames leave the PC is an ordinary dialog; None when there is none or it cannot see."""
        try:
            provider = self.api.providers.make(VISION_TASK)
        except ValueError:
            return None
        return provider if getattr(provider, "supports_images", False) else None

    def vision_review(self, template: dict, preview_png, *, provider=None) -> list:
        """Addendum r3: "with a vision model connected, it looks at its own preview and fixes visible problems
        before showing it". The preview goes to ``provider`` (vision_provider()) with the template's name; the
        answer is a short list of visible problems (text cut off, hard to read, overlapping, off the picture), each
        a sentence for ``refine``. No provider, no picture or a failing model: no remarks, nothing changes."""
        if provider is None or not preview_png or not Path(preview_png).is_file():
            return []
        name = str((template or {}).get("name", "") or "the template")
        prompt = (f"This is a preview of the motion graphics template \"{name}\" over an empty video frame. List the "
                  "problems you can SEE in it: text cut off at an edge, text too small or too low in contrast to "
                  "read, parts overlapping each other, parts outside the picture, an empty or broken part. Each "
                  "problem in one short sentence saying what to change. An empty list when it looks right.")
        try:
            answer = provider.complete_json(VISION_SYSTEM, prompt, REVIEW_SCHEMA, images=[str(preview_png)])
        except (ValueError, RuntimeError, OSError):
            return []
        problems = answer.get("problems", []) if isinstance(answer, dict) else []
        return [str(item).strip()[:200] for item in problems if str(item).strip()][:6]

    # -- approval -------------------------------------------------------------------------------
    def approve(self, template: dict, *, name: str = "", use_when: str = "", preview=None, assets=None,
                fonts=None) -> str:
        """The owner approved: save into the core library (a new entry: the library's own ids are never reused)."""
        if not isinstance(template, dict):
            raise StudioError("Generate or upload a template first.")
        final = deepcopy(template)
        final.pop("id", None)
        if name and name.strip():
            final["name"] = name.strip()[:80]
        if use_when and use_when.strip():
            final["use_when"] = use_when.strip()[:400]
        final["author"] = AUTHOR
        final.setdefault("source", "generated")
        final.setdefault("created", _stamp())
        final["updated"] = _stamp()
        problems = self.problems(final)
        if problems:
            raise StudioError("The template still has problems:\n" + "\n".join(problems))
        return str(self.api.templates.save(final, assets=assets or None, fonts=fonts or None, preview=preview))

    def insert(self, template_id: str, values: dict | None = None):
        """Insert the saved template into the sequence at the playhead through the command layer (one undo)."""
        args = {"template_id": template_id}
        if values:
            args["values"] = values
        return self.api.run_command("template.insert", args)


# ----------------------------------------------------------------------------- the install check
SELF_CHECK_DESCRIPTION = ("A lower third: the speaker's name in a bold heading font with the role below it in a "
                          "smaller line, on an accent-coloured bar that slides in from the left and out again.")


def run_self_check(api) -> dict:
    """The Self-Test's extension check: generate one template, save it, read it back and delete it.

    The built-in example answers through a scripted provider, so the check is quick and runs on every PC. A real
    model is asked only when the extension setting ``self_check_uses_model`` is on (Template Studio's data folder,
    settings.json) and the chosen provider stays on the PC: the Self-Test never pays for a provider and never
    starts a model server on its own."""
    studio = Studio(api)
    examples = studio.examples()
    if not examples:
        return {"ok": False, "detail": "The core offered no example template."}
    provider, used = ExampleProvider(examples[0]), "the built-in example"
    try:
        wants_model = bool(api.settings.get("self_check_uses_model", False))
    except (AttributeError, ValueError):
        wants_model = False
    if wants_model:
        try:
            choice = api.providers.choice(TASK) or {}
            configured = {p.get("id"): p for p in api.providers.list() if p.get("configured")}
        except ValueError:
            choice, configured = {}, {}
        chosen = choice.get("provider")
        if chosen in configured and not configured[chosen].get("leaves_pc"):
            try:
                provider, used = api.providers.make(TASK), f"the configured local model ({chosen})"
            except ValueError:
                pass
    notes = []
    try:
        result = studio.generate(SELF_CHECK_DESCRIPTION, provider=provider)
        if result.problems and not isinstance(provider, ExampleProvider):
            raise StudioError("; ".join(result.problems))
    except Exception as error:  # A real model may be down or answer badly: the pipeline is still checked.
        if isinstance(provider, ExampleProvider):
            return {"ok": False, "detail": f"Generation from the built-in example failed: {error}"}
        notes.append(f"{used} failed ({str(error)[:200]}); the built-in example answered instead")
        used = "the built-in example"
        result = studio.generate(SELF_CHECK_DESCRIPTION, provider=ExampleProvider(examples[0]))
    if result.problems:
        return {"ok": False, "detail": "The built-in example did not validate: " + "; ".join(result.problems)}
    preview = None
    try:
        preview = studio.preview(result.template, Path(api.data_dir) / "self-check-preview.png")
        notes.append("preview rendered")
    except Exception as error:  # The store renders its own preview; a renderer problem is reported, not fatal.
        notes.append(f"preview skipped ({str(error)[:120]})")
    ident = studio.approve(result.template, name=f"Self-check {time.strftime('%H:%M:%S')}", preview=preview)
    try:
        listed = any(str(item.get("id")) == ident for item in api.templates.list())
        read_back = api.templates.get(ident)
        same = isinstance(read_back, dict) and read_back.get("name", "").startswith("Self-check")
    finally:
        api.templates.delete(ident)
        if preview is not None:
            Path(preview).unlink(missing_ok=True)
    gone = all(str(item.get("id")) != ident for item in api.templates.list())
    ok = listed and same and gone
    detail = (f"generated with {used} in {result.rounds + 1} answer(s), saved as {ident}, listed, read back and "
              f"deleted" + (f" ({'; '.join(notes)})" if notes else ""))
    if not ok:
        detail = f"saved as {ident}: listed={listed}, read back={same}, deleted={gone}"
    return {"ok": ok, "detail": detail}
