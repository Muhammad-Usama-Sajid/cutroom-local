"""Cutroom template format, version 2 (docs/TEMPLATE_FORMAT_V2.md; order of work step 11).

A template is DATA the core owns: an embedded project (the motion system: layers, shapes, text, pictures, keyframes,
groups) plus the parameters a person, a model or the Auto Edit planner may fill in - text, colour, image, number,
font, duration and a repeater for lists of items. The AI Template Studio extension only produces this format; the
library (TemplateStore) validates every template at save time and keeps it usable when the extension is gone. A
template never contains code.

Validation reports EVERY problem at once (TemplateError, one line each), so a model can fix them all in one round.
instantiate() turns a template and its values into an ordinary editable composition: the values go to their
target layers by source name, each repeater clones its prototype group once per item (shifted in time and
position), the duration is applied like template_fields (intro keys stay, outro keys follow the end) and another
aspect uses the template's variant or the authored composition scaled and centred on the new canvas.
"""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
import time
import uuid
import zipfile

FORMAT = "cutroom-template"
VERSION = 2
ASPECTS = ("16:9", "9:16", "1:1", "4:5")
SHAPES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:5": (1080, 1350)}
PARAMETER_KINDS = ("text", "color", "image", "number", "font", "duration", "repeater")
COLOR_PROPERTIES = ("color", "background", "stroke_color", "gradient_color")
NUMBER_PROPERTIES = ("font_size", "x", "y", "width", "height", "letter_spacing", "bold", "italic")
TARGET_PROPERTIES = ("text", *COLOR_PROPERTIES, "font_family", *NUMBER_PROPERTIES, "path")
# Which properties suit each kind of parameter (a duration has no targets; a repeater's items carry their own).
KIND_PROPERTIES = {"text": ("text",), "color": COLOR_PROPERTIES, "image": ("path",), "number": NUMBER_PROPERTIES,
                   "font": ("font_family",), "duration": ()}
BRAND_ROLES = {"color": ("primary", "accent", "background", "text", "caption_highlight"),
               "font": ("heading", "body", "caption"), "image": ("logo",)}
SOURCES = ("generated", "prompt", "selection", "import")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
FONT_SUFFIXES = (".ttf", ".otf", ".ttc")
MAX_PARAMETERS = 40
MAX_TAGS = 12
MAX_ITEMS = 50
MAX_INSTANCE_LAYERS = 400
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_TEMPLATE_BYTES = 100 * 1024 * 1024
MIN_DURATION_MS, MAX_DURATION_MS = 500, 600_000

_ID = re.compile(r"tpl-[0-9a-f]{12}")
_KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_STAMP = "%Y-%m-%d %H:%M:%S"


class TemplateError(ValueError):
    """A template, its values or its library files are not usable; the message lists every problem, one per line."""

    def __init__(self, problems):
        if isinstance(problems, str):
            problems = [problems]
        self.problems = list(problems)
        super().__init__("\n".join(self.problems))


def new_template_id() -> str:
    return f"tpl-{uuid.uuid4().hex[:12]}"


def aspect_of(width: int, height: int) -> str:
    """The listed aspect nearest to a canvas (16:9 for a landscape sequence, 9:16 for a Short, ...)."""
    ratio = math.log(max(1, width) / max(1, height))
    return min(ASPECTS, key=lambda aspect: abs(ratio - math.log(SHAPES[aspect][0] / SHAPES[aspect][1])))


def _shape_matches(width, height, aspect: str) -> bool:
    wanted = SHAPES[aspect][0] / SHAPES[aspect][1]
    return type(width) is int and type(height) is int and height > 0 and abs(width / height - wanted) <= wanted * 0.02


def _safe_name(name) -> bool:
    """A plain file name inside the template folder: no folders, no "..", no absolute path."""
    return (isinstance(name, str) and 0 < len(name) <= 128 and name == Path(name).name and ".." not in name
            and "\0" not in name and not name.startswith("."))


def _plain(value, limit: int) -> bool:
    return isinstance(value, str) and len(value) <= limit and "\0" not in value


# ----------------------------------------------------------------------------- the composition's layers
def _layers(project) -> dict:
    """{source name: [sources]} - a target names a layer by its source name."""
    found = {}
    for source in project.sources:
        found.setdefault(source.name, []).append(source)
    return found


def _group_clip(project, name: str):
    for clip in project.clips:
        if clip.is_group and project.source(clip.source_id).name == name:
            return clip
    return None


def _group_layers(project, group) -> dict:
    """{source name: [sources]} of the layers inside a prototype group."""
    from layer_groups import descendants
    found = {}
    for clip in descendants(project, group.id):
        source = project.source(clip.source_id)
        found.setdefault(source.name, []).append(source)
    return found


def _property_fits(source, prop: str) -> str:
    """"" when the property applies to this layer, else why not."""
    graphic = source.graphic
    if prop == "path":
        if source.media_type == "Image" or (graphic is not None and graphic.kind == "image"):
            return ""
        return "is not a picture layer"
    if graphic is None or graphic.kind in ("composition", "null", "adjustment"):
        return "is not a text, shape or picture layer"
    if prop in ("text", "font_family", "font_size", "bold", "italic", "letter_spacing") and graphic.kind != "text":
        return "is not a text layer"
    if prop in COLOR_PROPERTIES and graphic.kind == "image":
        return "is a picture, which has no colour"
    return ""


def _target_problems(target, kind: str, layers: dict, where: str) -> list[str]:
    if not isinstance(target, dict) or not isinstance(target.get("layer"), str) or not isinstance(target.get("property"), str):
        return [f"{where}: each target is {{\"layer\": \"<layer name>\", \"property\": \"<property>\"}}."]
    layer, prop = target["layer"], target["property"]
    found = []
    if prop not in TARGET_PROPERTIES:
        found.append(f"{where}: unknown property '{prop}' (use {', '.join(TARGET_PROPERTIES)}).")
    elif prop not in KIND_PROPERTIES.get(kind, ()):
        found.append(f"{where}: a {kind} parameter cannot set '{prop}' (it sets {', '.join(KIND_PROPERTIES.get(kind, ())) or 'nothing'}).")
    if layers is None:
        return found
    sources = layers.get(layer, [])
    if not sources:
        found.append(f"{where}: no layer named '{layer}' in the composition (targets name layers by their source name).")
    elif len(sources) > 1:
        found.append(f"{where}: {len(sources)} layers are named '{layer}'; names used as targets must be unique.")
    elif prop in TARGET_PROPERTIES and not found:
        reason = _property_fits(sources[0], prop)
        if reason:
            found.append(f"{where}: layer '{layer}' {reason}, so it cannot take '{prop}'.")
    return found


# ----------------------------------------------------------------------------- validation
def _check_parameter(parameter, where: str, layers, assets: dict, *, in_repeater=False) -> list[str]:
    """Problems of one parameter declaration (a repeater's items are checked with in_repeater=True)."""
    found = []
    if not isinstance(parameter, dict):
        return [f"{where}: a parameter is a JSON object."]
    key = parameter.get("key")
    if not isinstance(key, str) or not _KEY.fullmatch(key):
        found.append(f"{where}: the key must be a-z, 0-9 and _ (starting with a letter, at most 32 characters).")
    kind = parameter.get("kind")
    if kind not in PARAMETER_KINDS or (in_repeater and kind in ("repeater", "duration")):
        allowed = [k for k in PARAMETER_KINDS if not in_repeater or k not in ("repeater", "duration")]
        found.append(f"{where}: unknown kind '{kind}' (use {', '.join(allowed)}).")
        return found
    if "label" in parameter and not _plain(parameter["label"], 80):
        found.append(f"{where}: the label is text of at most 80 characters.")
    role = parameter.get("brand_role")
    if role is not None and role not in BRAND_ROLES.get(kind, ()):
        roles = BRAND_ROLES.get(kind)
        found.append(f"{where}: brand_role '{role}' is not a {kind} role" + (f" (use {', '.join(roles)})." if roles else "; only colours, fonts and images bind to a Brand Kit."))
    default = parameter.get("default")
    if kind == "text":
        limit = parameter.get("max_length", 2000)
        if type(limit) is not int or not 1 <= limit <= 2000:
            found.append(f"{where}: max_length is a whole number from 1 to 2000.")
            limit = 2000
        if not _plain(default, limit):
            found.append(f"{where}: the default is text of at most {limit} characters.")
    elif kind == "color":
        if not isinstance(default, str) or not _HEX.fullmatch(default):
            found.append(f"{where}: the default colour is #rrggbb.")
    elif kind == "image":
        if not _plain(default, 1024) or ".." in Path(default).parts:
            found.append(f"{where}: the default is \"\" (no picture) or a picture file; no '..' paths.")
        elif default.startswith("assets/") and default[len("assets/"):] not in assets:
            found.append(f"{where}: the default '{default}' is not in the template's assets.")
    elif kind == "number":
        low, high, step = parameter.get("min"), parameter.get("max"), parameter.get("step")
        numbers = all(type(v) in (int, float) and math.isfinite(v) for v in (low, high, default))
        if not numbers:
            found.append(f"{where}: min, max and default are numbers.")
        elif not low <= default <= high:
            found.append(f"{where}: min <= default <= max is needed ({low}, {default}, {high}).")
        if step is not None and (type(step) not in (int, float) or not step > 0):
            found.append(f"{where}: step is a positive number.")
    elif kind == "font":
        if not _plain(default, 256) or not default.strip():
            found.append(f"{where}: the default is a font family name.")
    elif kind == "duration":
        low, high = parameter.get("min", MIN_DURATION_MS), parameter.get("max", MAX_DURATION_MS)
        if type(low) is not int or type(high) is not int or not MIN_DURATION_MS <= low <= high <= MAX_DURATION_MS:
            found.append(f"{where}: min and max are whole milliseconds, {MIN_DURATION_MS} to {MAX_DURATION_MS}.")
        elif type(default) is not int or not low <= default <= high:
            found.append(f"{where}: the default is whole milliseconds between min and max.")
    if kind == "repeater":
        found.extend(_check_repeater(parameter, where, layers, assets))
        return found
    targets = parameter.get("targets", [])
    if not isinstance(targets, list) or len(targets) > 40:
        found.append(f"{where}: targets is a list of at most 40 entries.")
    else:
        for index, target in enumerate(targets):
            found.extend(_target_problems(target, kind, layers, f"{where} target {index + 1}"))
    return found


def _check_repeater(parameter, where: str, layers, assets: dict) -> list[str]:
    found = []
    low, high = parameter.get("min_items"), parameter.get("max_items")
    if type(low) is not int or type(high) is not int or not 1 <= low <= high <= MAX_ITEMS:
        found.append(f"{where}: min_items and max_items are whole numbers, 1 <= min_items <= max_items <= {MAX_ITEMS}.")
    spacing = parameter.get("spacing_ms", 0)
    if type(spacing) is not int or not 0 <= spacing <= MAX_DURATION_MS:
        found.append(f"{where}: spacing_ms is whole milliseconds from 0 to {MAX_DURATION_MS}.")
    offset = parameter.get("offset", {"x": 0, "y": 0})
    if (not isinstance(offset, dict) or set(offset) - {"x", "y"}
            or any(type(offset.get(axis, 0)) not in (int, float) or abs(offset.get(axis, 0)) > 16384 for axis in ("x", "y"))):
        found.append(f"{where}: offset is {{\"x\": px, \"y\": px}} (each within 16384).")
    group = parameter.get("group")
    inner = None
    if not isinstance(group, str) or not group:
        found.append(f"{where}: group names the prototype layer group in the composition.")
    elif layers is not None:
        project = layers.get("__project__")
        clip = _group_clip(project, group) if project is not None else None
        if clip is None:
            found.append(f"{where}: no layer group named '{group}' in the composition (group layers with that name first).")
        else:
            inner = _group_layers(project, clip)
    items = parameter.get("item")
    item_keys = {}
    if not isinstance(items, list) or not 1 <= len(items) <= 20:
        found.append(f"{where}: item is a list of 1 to 20 parameters (text, color, image, number or font).")
    else:
        for index, item in enumerate(items):
            inner_where = f"{where} item {index + 1}"
            found.extend(_check_parameter(item, inner_where, inner if layers is not None else None, assets, in_repeater=True))
            key = item.get("key") if isinstance(item, dict) else None
            if isinstance(key, str):
                if key in item_keys:
                    found.append(f"{inner_where}: the key '{key}' is used twice in this repeater.")
                item_keys[key] = item
    default = parameter.get("default")
    if not isinstance(default, list):
        found.append(f"{where}: the default is a list of item value objects.")
    elif type(low) is int and type(high) is int and not low <= len(default) <= high:
        found.append(f"{where}: the default has {len(default)} items; min_items..max_items is {low}..{high}.")
    elif item_keys:
        for index, values in enumerate(default):
            if not isinstance(values, dict):
                found.append(f"{where} default item {index + 1}: a value object is needed.")
                continue
            for key, value in values.items():
                if key not in item_keys:
                    found.append(f"{where} default item {index + 1}: unknown key '{key}'.")
                elif isinstance(item_keys[key], dict) and item_keys[key].get("kind") in KIND_PROPERTIES:
                    _, errors = _coerce(item_keys[key], value, f"{where} default item {index + 1} '{key}'")
                    found.extend(errors)
    return found


def _check_project(data, where: str, aspect, needs_clip=True):
    """(Project or None, problems) of an embedded project."""
    from composition_data import checked_project
    if not isinstance(data, dict):
        return None, [f"{where}: an embedded project (Project.to_dict()) is needed."]
    try:
        project = checked_project(data)
    except (ValueError, TypeError) as error:
        return None, [f"{where}: {error}"]
    found = []
    if needs_clip and not project.clips:
        found.append(f"{where}: the project has no layers (clips).")
    if aspect in SHAPES and not _shape_matches(project.width, project.height, aspect):
        found.append(f"{where}: {project.width}x{project.height} is not the shape of {aspect} (for example {SHAPES[aspect][0]}x{SHAPES[aspect][1]}).")
    for source in project.sources:
        path = source.path if source.media_type != "Graphic" else (source.graphic.text if source.graphic.kind == "image" else "")
        if path and ".." in Path(path).parts:
            found.append(f"{where}: layer '{source.name}' uses a '..' path; files live inside the template folder.")
    return project, found


def problems(template) -> list[str]:
    """Every problem of a template, in plain words; [] when it is valid."""
    if not isinstance(template, dict):
        return ["A template is a JSON object."]
    found = []
    if template.get("format") != FORMAT:
        found.append(f"format must be \"{FORMAT}\".")
    if template.get("version") != VERSION:
        found.append(f"version must be {VERSION}.")
    ident = template.get("id", "")
    if ident not in ("", None) and (not isinstance(ident, str) or not _ID.fullmatch(ident)):
        found.append("id is tpl- followed by 12 hex characters (leave it out: it is assigned when saved).")
    name = template.get("name")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or "\0" in name:
        found.append("name is 1 to 80 characters.")
    use_when = template.get("use_when")
    if not isinstance(use_when, str) or not 1 <= len(use_when.strip()) <= 400:
        found.append("use_when says in 1 to 400 characters what the template is for (the Auto Edit planner reads it).")
    tags = template.get("tags", [])
    if not isinstance(tags, list) or len(tags) > MAX_TAGS or not all(_plain(tag, 32) and tag.strip() for tag in tags):
        found.append(f"tags is a list of at most {MAX_TAGS} short words.")
    aspects = template.get("aspects")
    if not isinstance(aspects, list) or not aspects or len(set(aspects)) != len(aspects) or not set(aspects) <= set(ASPECTS):
        found.append(f"aspects is a nonempty list from {', '.join(ASPECTS)} (the first is the authored one).")
        aspects = []
    duration = template.get("duration_ms")
    if type(duration) is not int or not MIN_DURATION_MS <= duration <= MAX_DURATION_MS:
        found.append(f"duration_ms is whole milliseconds from {MIN_DURATION_MS} to {MAX_DURATION_MS}.")
    if not _plain(template.get("author", ""), 120):
        found.append("author is short text.")
    if template.get("source", "generated") not in SOURCES:
        found.append(f"source is one of {', '.join(SOURCES)}.")
    try:
        if len(json.dumps(template, ensure_ascii=False).encode("utf-8")) > MAX_JSON_BYTES:
            found.append("template.json is larger than 2 MB.")
    except (TypeError, ValueError):
        found.append("The template holds values that are not JSON (only objects, lists, text, numbers, true/false).")
    assets = template.get("assets", {})
    if not isinstance(assets, dict) or not all(_safe_name(key) and Path(key).suffix.lower() in IMAGE_SUFFIXES for key in assets):
        found.append(f"assets maps picture file names ({', '.join(IMAGE_SUFFIXES)}) in assets/ to their records; no folders or '..'.")
        assets = {}
    fonts = template.get("fonts", {})
    if not isinstance(fonts, dict):
        found.append("fonts maps a family name to {\"file\", \"licence\"} in fonts/.")
    else:
        for family, record in fonts.items():
            if not _plain(family, 256) or not family.strip() or not isinstance(record, dict):
                found.append(f"fonts: '{family}' needs a family name and a {{\"file\", \"licence\"}} record.")
                continue
            file, licence = record.get("file"), record.get("licence")
            if not _safe_name(file) or Path(file).suffix.lower() not in FONT_SUFFIXES:
                found.append(f"fonts '{family}': file is a .ttf, .otf or .ttc file name in fonts/.")
            if not _safe_name(licence):
                found.append(f"fonts '{family}': a licence text file in fonts/ is needed (fonts travel with their licence).")
    if "preview" in template and not _plain(template["preview"], 1024):
        found.append("preview is \"preview.png\" (rendered by the library; a resolved copy names its path).")
    project, errors = _check_project(template.get("composition"), "composition", aspects[0] if aspects else None)
    found.extend(errors)
    layers = None
    if project is not None:
        layers = _layers(project)
        layers["__project__"] = project
    variants = template.get("variants", {})
    if not isinstance(variants, dict):
        found.append("variants maps other listed aspects to inner projects.")
        variants = {}
    for aspect, data in variants.items():
        if aspect not in aspects or (aspects and aspect == aspects[0]):
            found.append(f"variants: '{aspect}' is not another aspect listed in aspects.")
            continue
        variant, errors = _check_project(data, f"variant {aspect}", aspect)
        found.extend(errors)
        if variant is not None and project is not None:
            missing = sorted(set(_layers(project)) - set(_layers(variant)))
            if missing:
                found.append(f"variant {aspect}: the layers {', '.join(repr(m) for m in missing[:6])} of the composition are missing (variants keep the same layer names).")
    parameters = template.get("parameters", [])
    if not isinstance(parameters, list) or len(parameters) > MAX_PARAMETERS:
        found.append(f"parameters is a list of at most {MAX_PARAMETERS} entries.")
        parameters = []
    keys, durations = {}, 0
    for index, parameter in enumerate(parameters):
        where = f"parameter {index + 1}" + (f" '{parameter.get('key')}'" if isinstance(parameter, dict) and isinstance(parameter.get("key"), str) else "")
        found.extend(_check_parameter(parameter, where, layers, assets))
        if isinstance(parameter, dict):
            key = parameter.get("key")
            if isinstance(key, str):
                if key in keys:
                    found.append(f"{where}: the key '{key}' is used twice.")
                keys[key] = parameter
            if parameter.get("kind") == "duration":
                durations += 1
    if durations > 1:
        found.append("Only one duration parameter is allowed (it sets the instance length).")
    if project is not None:
        total = sum(1 for _ in project.clips)
        for parameter in parameters:
            if isinstance(parameter, dict) and parameter.get("kind") == "repeater" and type(parameter.get("max_items")) is int:
                clip = _group_clip(project, parameter["group"]) if isinstance(parameter.get("group"), str) else None
                if clip is not None:
                    from layer_groups import descendants
                    total += (parameter["max_items"] - 1) * (1 + sum(1 for _ in descendants(project, clip.id)))
        if total > MAX_INSTANCE_LAYERS:
            found.append(f"With every repeater at max_items the instance would have {total} layers; at most {MAX_INSTANCE_LAYERS} are allowed.")
    return found


def validate(template) -> dict:
    """A normalized copy of a valid template (labels filled, text trimmed, optional fields present) or TemplateError."""
    found = problems(template)
    if found:
        raise TemplateError(found)
    data = deepcopy(template)
    data["id"] = data.get("id") or ""
    data["name"] = data["name"].strip()
    data["use_when"] = " ".join(data["use_when"].split())
    data["tags"] = [tag.strip() for tag in data.get("tags", [])]
    data.setdefault("author", "")
    data.setdefault("source", "generated")
    data.setdefault("variants", {})
    data.setdefault("assets", {})
    data.setdefault("fonts", {})
    data.setdefault("preview", "preview.png")
    data.setdefault("created", "")
    data.setdefault("updated", "")
    data.setdefault("parameters", [])
    for parameter in data["parameters"]:
        _normalize_parameter(parameter)
        for item in parameter.get("item", []):
            _normalize_parameter(item)
    return data


def _normalize_parameter(parameter: dict) -> None:
    parameter.setdefault("label", parameter["key"].replace("_", " ").capitalize())
    if parameter["kind"] == "text":
        parameter.setdefault("max_length", 2000)
    elif parameter["kind"] == "duration":
        parameter.setdefault("min", MIN_DURATION_MS)
        parameter.setdefault("max", MAX_DURATION_MS)
    elif parameter["kind"] == "repeater":
        parameter.setdefault("spacing_ms", 0)
        parameter.setdefault("offset", {"x": 0, "y": 0})
        parameter["offset"] = {"x": parameter["offset"].get("x", 0), "y": parameter["offset"].get("y", 0)}
    if parameter["kind"] != "repeater":
        parameter.setdefault("targets", [])


# ----------------------------------------------------------------------------- values
def defaults(template: dict) -> dict:
    """{key: default} for every parameter (a repeater: its default item list, each item completed)."""
    values = {}
    for parameter in template.get("parameters", []):
        if parameter["kind"] == "repeater":
            values[parameter["key"]] = [_complete_item(parameter, item) for item in parameter.get("default", [])]
        else:
            values[parameter["key"]] = deepcopy(parameter.get("default"))
    return values


def _complete_item(parameter: dict, values: dict) -> dict:
    item = {entry["key"]: deepcopy(entry.get("default")) for entry in parameter.get("item", [])}
    item.update(values)
    return item


def _coerce(parameter: dict, value, where: str):
    """(coerced value, problems) for one non-repeater parameter."""
    kind = parameter["kind"]
    if kind == "text":
        limit = parameter.get("max_length", 2000)
        if not isinstance(value, str) or "\0" in value:
            return value, [f"{where}: text is needed."]
        if len(value) > limit:
            return value, [f"{where}: at most {limit} characters ({len(value)} given)."]
        return value, []
    if kind == "color":
        if not isinstance(value, str) or not _HEX.fullmatch(value.strip()):
            return value, [f"{where}: a colour is #rrggbb."]
        return value.strip().lower(), []
    if kind == "image":
        if not _plain(value, 1024) or ".." in Path(value).parts:
            return value, [f"{where}: \"\" (no picture) or a picture file path is needed."]
        return value, []
    if kind == "number":
        if isinstance(value, bool) or type(value) not in (int, float) or not math.isfinite(value):
            return value, [f"{where}: a number is needed."]
        low, high = parameter.get("min", -math.inf), parameter.get("max", math.inf)
        if not low <= value <= high:
            return value, [f"{where}: {value} is outside {low}..{high}."]
        whole = all(type(v) is int for v in (parameter.get("min", 0), parameter.get("max", 0), parameter.get("default", 0), parameter.get("step", 1)))
        if whole and float(value).is_integer():
            value = int(value)
        return value, []
    if kind == "font":
        if not isinstance(value, str) or not value.strip() or len(value) > 256 or "\0" in value:
            return value, [f"{where}: a font family name is needed."]
        return value.strip(), []
    if kind == "duration":
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        low, high = parameter.get("min", MIN_DURATION_MS), parameter.get("max", MAX_DURATION_MS)
        if isinstance(value, bool) or type(value) is not int or not low <= value <= high:
            return value, [f"{where}: whole milliseconds from {low} to {high} are needed."]
        return value, []
    return value, [f"{where}: unknown kind."]


def _check_items(parameter: dict, items, where: str):
    """(coerced item list, problems) for a repeater value."""
    low, high = parameter.get("min_items", 1), parameter.get("max_items", MAX_ITEMS)
    if not isinstance(items, list):
        return items, [f"{where}: a list of items is needed."]
    if not low <= len(items) <= high:
        return items, [f"{where}: {len(items)} items given; {low} to {high} are allowed."]
    known = {entry["key"]: entry for entry in parameter.get("item", [])}
    result, found = [], []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            found.append(f"{where} item {index + 1}: a value object is needed.")
            continue
        unknown = sorted(set(item) - set(known))
        if unknown:
            found.append(f"{where} item {index + 1}: unknown key(s) {', '.join(unknown)}.")
        complete = _complete_item(parameter, {k: v for k, v in item.items() if k in known})
        for key, entry in known.items():
            complete[key], errors = _coerce(entry, complete[key], f"{where} item {index + 1} '{key}'")
            found.extend(errors)
        result.append(complete)
    return result, found


def check_values(template: dict, values) -> dict:
    """The given values, coerced and range-checked; unknown keys and bad values are refused in one TemplateError."""
    if not isinstance(values, dict):
        raise TemplateError(["Values are an object {key: value}."])
    known = {parameter["key"]: parameter for parameter in template.get("parameters", [])}
    found = [f"Unknown value '{key}' (this template has {', '.join(known) or 'no parameters'})."
             for key in values if key not in known]
    checked = {}
    for key, value in values.items():
        parameter = known.get(key)
        if parameter is None:
            continue
        where = f"'{key}'"
        if parameter["kind"] == "repeater":
            checked[key], errors = _check_items(parameter, value, where)
        else:
            checked[key], errors = _coerce(parameter, value, where)
        found.extend(errors)
    if found:
        raise TemplateError(found)
    return checked


def bind_brand_kit(template: dict, values: dict, kit: dict) -> dict:
    """``values`` with every parameter that has a brand_role filled from a resolved Brand Kit (brand_kit.py):
    colours from the kit's colour roles, fonts from its font families, a logo from its primary logo file."""
    bound = dict(values)
    if not isinstance(kit, dict):
        return bound
    for parameter in template.get("parameters", []):
        role, kind, key = parameter.get("brand_role"), parameter["kind"], parameter["key"]
        if not role:
            continue
        if kind == "color":
            colour = kit.get("colors", {}).get(role)
            if isinstance(colour, str) and _HEX.fullmatch(colour):
                bound[key] = colour.lower()
        elif kind == "font":
            family = (kit.get("fonts", {}).get(role) or {}).get("family")
            if isinstance(family, str) and family.strip():
                bound[key] = family.strip()
        elif kind == "image" and role == "logo":
            logos = kit.get("logos", {})
            record = logos.get("primary") or next((logos.get(r) for r in ("light", "dark", "icon") if logos.get(r)), None)
            if isinstance(record, dict) and record.get("file"):
                bound[key] = str(record["file"])
    return bound


def instance_record(template: dict, values: dict, aspect: str = "") -> dict:
    """What an instance keeps on Graphic.template: the library template's id and version, its values and aspect."""
    return {"id": template["id"], "version": template["version"], "values": deepcopy(values),
            "aspect": aspect or (template.get("aspects") or [""])[0]}


# ----------------------------------------------------------------------------- instantiation
def _fit_project(child, width: int, height: int) -> tuple:
    """Scale and centre a composition on a width x height canvas (pixel geometry only); returns the fit
    (scale, dx, dy) that authored pixel values go through."""
    if (child.width, child.height) == (width, height):
        return 1.0, 0.0, 0.0
    scale = min(width / child.width, height / child.height)
    dx, dy = (width - child.width * scale) / 2, (height - child.height * scale) / 2
    for source in child.sources:
        graphic = source.graphic
        if source.media_type == "Graphic":
            source.width, source.height = width, height
        if graphic is None or graphic.kind in ("composition", "null", "adjustment"):
            continue
        graphic.x, graphic.y = graphic.x * scale + dx, graphic.y * scale + dy
        graphic.width, graphic.height = max(1.0, graphic.width * scale), max(1.0, graphic.height * scale)
        graphic.font_size = max(1.0, graphic.font_size * scale)
        graphic.letter_spacing *= scale
        graphic.stroke_width *= scale
    for clip in child.clips:
        for effect in clip.effects:
            if effect.kind != "transform":
                continue
            for axis in ("x", "y"):
                effect.params[axis] = effect.params.get(axis, 0.0) * scale
                for key in effect.keyframes.get(axis, []):
                    key.value *= scale
    child.width, child.height = width, height
    return scale, dx, dy


def _apply_duration(child, duration: int) -> None:
    """The instance length: layers that reach the end are extended or shortened; intro keys stay, outro keys
    follow the end (template_fields)."""
    from template_fields import _retime
    old_end = child.duration_ms
    if duration == old_end:
        return
    for clip in child.clips:
        if clip.end_ms >= old_end:
            _retime(clip, old_end, duration)
            source = child.source(clip.source_id)
            if source.is_still:
                source.duration_ms = max(source.duration_ms, clip.duration_ms)


def _shift_transform(clip, dx: float, dy: float) -> None:
    """Move a layer by (dx, dy) px through its Transform effect (keyed positions move with it)."""
    from effects import new_effect
    transform = next((e for e in clip.effects if e.kind == "transform"), None)
    if transform is None:
        transform = new_effect("transform")
        clip.effects.append(transform)
    for axis, delta in (("x", dx), ("y", dy)):
        if not delta:
            continue
        transform.params[axis] = transform.params.get(axis, 0.0) + delta
        for key in transform.keyframes.get(axis, []):
            key.value += delta


def _expand_repeater(child, parameter: dict, count: int, scale: float) -> list[dict]:
    """Clone the prototype group once per further item; [{layer name: [sources]}] per item, the first being
    the prototype itself. Clone i starts i x spacing_ms later and sits i x offset further; a clone that would
    end after the composition is shortened to it (outro keys follow), one that would start after it is refused."""
    from layer_groups import descendants
    from project import Track, new_id
    from template_fields import _retime
    group = _group_clip(child, parameter["group"])
    if group is None:
        raise TemplateError([f"The repeater '{parameter['key']}' names the group '{parameter['group']}', which the composition does not have."])
    members = list(descendants(child, group.id))
    prototype = [group, *members]
    order = {track.id: index for index, track in enumerate(child.tracks)}
    track_ids = sorted({clip.track_id for clip in prototype}, key=order.get)
    copies = [{}]
    for clip in members:
        source = child.source(clip.source_id)
        copies[0].setdefault(source.name, []).append(source)
    end = child.duration_ms
    spacing, offset = parameter.get("spacing_ms", 0), parameter.get("offset", {"x": 0, "y": 0})
    insert_at = max(order[t] for t in track_ids) + 1
    for index in range(1, count):
        shift = index * spacing
        if shift >= group.duration_ms:
            raise TemplateError([f"'{parameter['key']}': item {index + 1} would start after the template ends "
                                 f"({count} items {spacing} ms apart need more than {shift} ms); set a longer duration or fewer items."])
        track_map = {}
        for track_id in track_ids:
            track = child.track(track_id)
            copy = deepcopy(track)
            copy.id, copy.name = new_id(), f"{track.name} {index + 1}"
            child.tracks.insert(insert_at, copy)
            insert_at += 1
            track_map[track_id] = copy.id
        source_map, names = {}, {}
        clip_map = {clip.id: new_id() for clip in prototype}
        for clip in prototype:
            source = child.source(clip.source_id)
            if source.id not in source_map:
                copy = deepcopy(source)
                copy.id = new_id()
                child.sources.append(copy)
                source_map[source.id] = copy
                if clip is not group:
                    names.setdefault(copy.name, []).append(copy)
            new = deepcopy(clip)
            new.id = clip_map[clip.id]
            new.source_id = source_map[clip.source_id].id
            new.track_id = track_map[clip.track_id]
            new.parent_id = clip_map.get(clip.parent_id, clip.parent_id)
            new.start_ms += shift
            if new.end_ms > end:
                try:
                    _retime(new, new.end_ms, end)
                except ValueError as error:
                    raise TemplateError([f"'{parameter['key']}' item {index + 1}: {error}"]) from error
            for effect in new.effects:
                effect.id = new_id()
            if clip is group:
                _shift_transform(new, offset.get("x", 0) * index * scale, offset.get("y", 0) * index * scale)
            child.clips.append(new)
        copies.append(names)
    return copies


def _apply_target(child, source, prop: str, value, fit: tuple) -> None:
    if prop == "path":
        if value == "":
            # No picture: the layer is left out of the instance (the renderer reads every picture layer's file,
            # so a hidden placeholder is not an option); the template keeps it for the next value.
            child.clips = [clip for clip in child.clips if clip.source_id != source.id]
            child.sources = [item for item in child.sources if item.id != source.id]
            return
        if source.media_type == "Image":
            source.path = value
        else:
            source.graphic.text = value
        for clip in child.clips:
            if clip.source_id == source.id:
                clip.enabled = True
        return
    graphic = source.graphic
    scale, dx, dy = fit
    if prop in ("bold", "italic"):
        setattr(graphic, prop, bool(value))
    elif prop in ("x", "y"):  # Authored pixels go through the fit like the composition's own geometry.
        setattr(graphic, prop, float(value) * scale + (dx if prop == "x" else dy))
    elif prop in NUMBER_PROPERTIES:
        setattr(graphic, prop, float(value) * scale)
    else:
        setattr(graphic, prop, value)


def _apply_targets(child, parameter: dict, value, layers: dict, where: str, fit: tuple) -> None:
    for target in parameter.get("targets", []):
        sources = layers.get(target["layer"], [])
        if not sources:
            raise TemplateError([f"{where}: no layer named '{target['layer']}'."])
        for source in sources:
            _apply_target(child, source, target["property"], value, fit)


def _merge_file_sources(child) -> None:
    """Two layers showing the same picture file share one source (a project refuses duplicate file paths)."""
    from project import normalized_path
    keep = {}
    kept = []
    for source in child.sources:
        if source.media_type == "Graphic":
            kept.append(source)
            continue
        key = normalized_path(source.path)
        if key in keep:
            for clip in child.clips:
                if clip.source_id == source.id:
                    clip.source_id = keep[key].id
            continue
        keep[key] = source
        kept.append(source)
    child.sources = kept


MEASURED_KINDS = ("text", "font", "number")  # Values that change how big a measured word is.


def _measure_again(child, template: dict, values: dict, fit: tuple) -> None:
    """A generated template whose boxes were measured from its words (kinetic type) is measured again when a word,
    the font or the size differs from what it was made with, so a bigger or longer word is not cut off at its old
    box. Other templates keep their authored boxes."""
    generator = template.get("generator")
    if not isinstance(generator, dict) or generator.get("kind") != "kinetic":
        return
    made = defaults(template)
    if all(values.get(p["key"]) == made.get(p["key"]) for p in template.get("parameters", [])
           if p["kind"] in MEASURED_KINDS):
        return
    from kinetic_type import relayout
    relayout(child, fit)


def instantiate(template: dict, values: dict | None = None, aspect: str = "", *, size: tuple | None = None) -> dict:
    """The inner project (plain dict) of an instance: the aspect's composition (its variant, or the authored one
    fitted to the aspect's canvas - or to ``size`` (width, height) when given), the duration applied, repeaters
    expanded, every value on its target layers (kinetic type's words measured again when their text, font or size
    changed). ``values`` complete the defaults (checked and coerced first)."""
    from composition_data import checked_project
    from project import new_id
    given = check_values(template, values or {})
    merged = {**defaults(template), **given}
    aspects = template.get("aspects") or ["16:9"]
    aspect = aspect or aspects[0]
    if aspect not in ASPECTS:
        raise TemplateError([f"Unknown aspect '{aspect}' (use {', '.join(ASPECTS)})."])
    data = template.get("variants", {}).get(aspect) if aspect != aspects[0] else None
    child = checked_project(deepcopy(data if data is not None else template["composition"]))
    child.id = new_id()
    child.name = template.get("name", child.name)
    width, height = size or SHAPES[aspect]
    if size is None and data is None and aspect == aspects[0]:
        width, height = child.width, child.height
    fit = _fit_project(child, int(width), int(height))
    for parameter in template.get("parameters", []):
        if parameter["kind"] == "duration":
            _apply_duration(child, merged[parameter["key"]])
    for parameter in template.get("parameters", []):
        if parameter["kind"] != "repeater":
            continue
        items = merged[parameter["key"]]
        copies = _expand_repeater(child, parameter, len(items), fit[0])
        for index, (item, names) in enumerate(zip(items, copies)):
            for entry in parameter.get("item", []):
                _apply_targets(child, entry, item[entry["key"]], names,
                               f"'{parameter['key']}' item {index + 1} '{entry['key']}'", fit)
    if len(child.clips) > MAX_INSTANCE_LAYERS:
        raise TemplateError([f"This instance would have {len(child.clips)} layers; at most {MAX_INSTANCE_LAYERS} are allowed."])
    layers = _layers(child)
    for parameter in template.get("parameters", []):
        if parameter["kind"] in ("repeater", "duration"):
            continue
        _apply_targets(child, parameter, merged[parameter["key"]], layers, f"'{parameter['key']}'", fit)
    _measure_again(child, template, merged, fit)
    _merge_file_sources(child)
    try:
        child.validate()
    except ValueError as error:
        raise TemplateError([f"The instance is not a valid composition: {error}"]) from error
    return child.to_dict()


# ----------------------------------------------------------------------------- the planner and the model
def _brief(parameter: dict) -> str:
    kind = parameter["kind"]
    if kind == "repeater":
        inner = ", ".join(_brief(item) for item in parameter.get("item", []))
        return f"{parameter['key']} (repeater, {parameter.get('min_items', 1)}-{parameter.get('max_items', MAX_ITEMS)} items of {inner})"
    if kind == "number":
        return f"{parameter['key']} (number {parameter.get('min', '')}..{parameter.get('max', '')})"
    if kind == "duration":
        return f"{parameter['key']} (duration ms {parameter.get('min', MIN_DURATION_MS)}..{parameter.get('max', MAX_DURATION_MS)})"
    if kind == "color":
        return f"{parameter['key']} (color #rrggbb)"
    if kind == "image":
        return f"{parameter['key']} (image file path or \"\")"
    return f"{parameter['key']} ({kind})"


def prompt_text(templates) -> str:
    """The library for the Auto Edit planner: one line per template with its id, name, what it is for and the
    value keys with their kinds. "" when the library is empty."""
    lines = []
    for template in templates:
        if not isinstance(template, dict) or not template.get("id"):
            continue
        use_when = " ".join(str(template.get("use_when", "")).split())
        if len(use_when) > 200:
            use_when = use_when[:197].rstrip() + "..."
        values = "; ".join(_brief(p) for p in template.get("parameters", []) if isinstance(p, dict) and p.get("key"))
        lines.append(f"- {template['id']} \"{template.get('name', '')}\" ({'/'.join(template.get('aspects', []))}, "
                     f"{template.get('duration_ms', 0)} ms): {use_when} Values: {values or 'none'}")
    if not lines:
        return ""
    return ("Library templates: insert one with template.insert(template_id, values, start_ms) - values is an object "
            "with these keys (any left out keep their defaults); change a placed instance with template.values.\n"
            + "\n".join(lines))


FORMAT_SPEC = """Cutroom template format, version 2. A template is one JSON object (template.json) - data only, never code:
{"format": "cutroom-template", "version": 2, "name": "...", "use_when": "what it is for, in plain words",
 "tags": ["..."], "aspects": ["16:9"], "duration_ms": 5000, "parameters": [...], "composition": {...},
 "variants": {"9:16": {...}}, "assets": {"logo.png": {}}, "fonts": {"Family": {"file": "x.ttf", "licence": "OFL.txt"}},
 "author": "...", "source": "generated"}
Rules:
- name 1-80 characters; use_when 1-400 characters (the Auto Edit planner reads it); tags at most 12 words;
  aspects a nonempty list from 16:9, 9:16, 1:1, 4:5 (the first is the authored one); duration_ms 500-600000;
  source one of generated, prompt, selection, import. Leave id out: it is assigned when saved.
- composition: a Cutroom project (Project.to_dict(): id, name, width, height, fps, sources, tracks, clips, markers)
  whose width x height has the shape of aspects[0] (16:9 = 1920x1080, 9:16 = 1080x1920, 1:1 = 1080x1080,
  4:5 = 1080x1350) with at least one clip. A layer is a clip on a Video track with a source; graphics are
  sources with media_type "Graphic", path "" and a graphic object: kind "text" (text, x, y, width, height,
  color, background, font_family, font_size, bold, italic, alignment, letter_spacing, stroke_color,
  stroke_width, gradient_color, gradient_angle), "rectangle", "ellipse", "path" (path_points), "image" (a
  picture file in text) or "null" (a group's source: a clip with is_group true, its children carrying
  parent_id). Animation: a clip's effects, e.g. {"id", "kind": "transform", "params": {"x", "y", "scale",
  "rotation", "opacity", "anchor_x", "anchor_y"}, "keyframes": {"opacity": [{"time_ms", "value",
  "interpolation": "cubic", "curve": [.42, 0, .58, 1]}]}} (keyframe times count from the clip's start);
  also "fade", "blur", "mask", "transform_3d". Clips on one track must not overlap.
- Every layer a target names exists by its source name, once. variants map other listed aspects to projects
  with the same layer names.
- parameters (at most 40): {"key": a-z 0-9 _, "kind", "label", "default", "targets": [{"layer": "<source
  name>", "property": "<property>"}], "brand_role"?}. Kinds and the properties they may set: text -> text
  (max_length 1-2000); color (#rrggbb) -> color, background, stroke_color, gradient_color; image ("" = no
  picture, or "assets/<file>") -> path (a picture layer: an Image source or a graphic of kind "image");
  number (min <= default <= max, optional step) -> font_size, x, y, width, height, letter_spacing, bold,
  italic; font (a family name) -> font_family; duration (min/max ms, at most one; it sets the instance
  length: keys in a layer's first half stay, keys in its second half move with the end); repeater: {"group":
  "<the prototype layer group's name>", "item": [non-repeater parameters whose targets name the group's
  child layers], "min_items" 1-50, "max_items" <= 50, "spacing_ms", "offset": {"x", "y"}, "default": [{item
  values}]} - the group is copied once per item, each copy shifted in time by spacing_ms and in position by
  offset. An instance has at most 400 layers.
- brand_role binds a parameter to the Brand Kit: colours primary, accent, background, text, caption_highlight;
  fonts heading, body, caption; images logo.
- assets and fonts are files inside the template folder (no absolute paths, no ..): pictures up to 20 MB each,
  100 MB in all; every font comes with its licence text. template.json is at most 2 MB.
Answer with the JSON object only."""


# ----------------------------------------------------------------------------- the two examples
def _keys(*points):
    from effects import Keyframe
    return [Keyframe(time, value, "cubic", [.42, 0, .58, 1]) for time, value in points]


def _graphic_source(ident: str, name: str, graphic, width: int, height: int, duration_ms: int):
    from project import Source
    return Source(ident, "", name, "Graphic", duration_ms, True, False, width, height, graphic=graphic)


def _group(project, ident: str, name: str, children, transform_keys: dict, duration_ms: int) -> None:
    """A layer group (a null source, a group clip with one Transform, the children parented to it)."""
    from effects import EFFECT_SPECS, Effect, Graphic
    from project import MAX_TIME_MS, Clip, Source, Track
    project.sources.append(Source(f"{ident}-src", "", name, "Graphic", MAX_TIME_MS, True, False, project.width,
                                  project.height, graphic=Graphic(kind="null", text="", x=0, y=0, width=1, height=1)))
    project.tracks.append(Track(f"{ident}-track", name, "Video"))
    effect = Effect(f"{ident}-fx", "transform", params=deepcopy(EFFECT_SPECS["transform"]["defaults"]),
                    keyframes=transform_keys)
    project.clips.append(Clip(ident, f"{ident}-src", f"{ident}-track", 0, 0, duration_ms, [effect], is_group=True))
    for clip in children:
        clip.parent_id = ident


def _lower_third_project(width: int, height: int) -> dict:
    from effects import Graphic
    from project import Clip, Project, Track
    w, h, length = width, height, 5000
    project = Project(id="lower-third", name="Lower third", width=w, height=h, fps=30, tracks=[])
    layers = (("card", "Card", Graphic(kind="rectangle", text="", x=w * .05, y=h * .70, width=w * .60, height=h * .22, color="#2358a8")),
              ("bar", "Accent", Graphic(kind="rectangle", text="", x=w * .05, y=h * .70, width=max(8, w * .008), height=h * .22, color="#ffd400")),
              ("name", "Name", Graphic(text="Your name", x=w * .075, y=h * .715, width=w * .55, height=h * .11, font_size=h * .06, bold=True)),
              ("role", "Role", Graphic(text="What they do", x=w * .075, y=h * .82, width=w * .55, height=h * .08, font_size=h * .038)))
    children = []
    for ident, name, graphic in layers:
        project.sources.append(_graphic_source(f"lt-{ident}", name, graphic, w, h, length))
        project.tracks.append(Track(f"lt-{ident}-track", name, "Video"))
        clip = Clip(f"lt-{ident}-clip", f"lt-{ident}", f"lt-{ident}-track", 0, 0, length)
        project.clips.append(clip)
        children.append(clip)
    _group(project, "lt-group", "Lower third", children,
           {"opacity": _keys((0, 0.0), (300, 1.0), (4700, 1.0), (5000, 0.0)), "x": _keys((0, -w * .1), (300, 0.0))}, length)
    project.validate()
    return project.to_dict()


def _numbered_steps_project() -> dict:
    from effects import Graphic
    from project import Clip, Project, Track
    w, h, length = 1920, 1080, 6000
    project = Project(id="numbered-steps", name="Numbered steps on a line", width=w, height=h, fps=30, tracks=[])
    top = (("title", "Title", Graphic(text="How it works", x=96, y=96, width=1500, height=130, font_size=64, bold=True)),
           ("line", "Line", Graphic(kind="rectangle", text="", x=96, y=560, width=1728, height=6, color="#2358a8")),
           ("logo", "Logo", Graphic(kind="image", text="assets/logo.png", x=1664, y=80, width=160, height=90)))
    for ident, name, graphic in top:
        project.sources.append(_graphic_source(f"ns-{ident}", name, graphic, w, h, length))
        project.tracks.append(Track(f"ns-{ident}-track", name, "Video"))
        project.clips.append(Clip(f"ns-{ident}-clip", f"ns-{ident}", f"ns-{ident}-track", 0, 0, length))
    step = (("dot", "Step dot", Graphic(kind="ellipse", text="", x=96, y=533, width=60, height=60, color="#2358a8")),
            ("text", "Step text", Graphic(text="Step", x=36, y=620, width=180, height=80, font_size=36, alignment="center")),
            ("picture", "Step picture", Graphic(kind="image", text="assets/step.png", x=36, y=330, width=180, height=180)))
    children = []
    for ident, name, graphic in step:
        project.sources.append(_graphic_source(f"ns-step-{ident}", name, graphic, w, h, length))
        project.tracks.append(Track(f"ns-step-{ident}-track", name, "Video"))
        clip = Clip(f"ns-step-{ident}-clip", f"ns-step-{ident}", f"ns-step-{ident}-track", 0, 0, length)
        project.clips.append(clip)
        children.append(clip)
    _group(project, "ns-step", "Step", children,
           {"opacity": _keys((0, 0.0), (300, 1.0)), "scale": _keys((0, 0.6), (300, 1.0))}, length)
    project.validate()
    return project.to_dict()


def _examples() -> list[dict]:
    lower_third = {
        "format": FORMAT, "version": VERSION, "id": "tpl-5c1e7a2b9d04", "name": "Lower third",
        "use_when": "Naming a speaker or a place on screen for a few seconds: a name line, a role line and a "
                    "coloured card that slides in at the bottom left.",
        "tags": ["lower third", "speaker", "name", "documentary"], "aspects": ["16:9", "9:16"], "duration_ms": 5000,
        "parameters": [
            {"key": "name", "kind": "text", "label": "Name", "default": "Your name", "max_length": 60,
             "targets": [{"layer": "Name", "property": "text"}]},
            {"key": "role", "kind": "text", "label": "Role", "default": "What they do", "max_length": 80,
             "targets": [{"layer": "Role", "property": "text"}]},
            {"key": "primary", "kind": "color", "label": "Card colour", "default": "#2358a8", "brand_role": "primary",
             "targets": [{"layer": "Card", "property": "color"}]},
            {"key": "accent", "kind": "color", "label": "Accent colour", "default": "#ffd400", "brand_role": "accent",
             "targets": [{"layer": "Accent", "property": "color"}]},
            {"key": "text_color", "kind": "color", "label": "Text colour", "default": "#ffffff", "brand_role": "text",
             "targets": [{"layer": "Name", "property": "color"}, {"layer": "Role", "property": "color"}]},
            {"key": "font", "kind": "font", "label": "Font", "default": "Segoe UI", "brand_role": "heading",
             "targets": [{"layer": "Name", "property": "font_family"}, {"layer": "Role", "property": "font_family"}]},
            {"key": "size", "kind": "number", "label": "Name size", "default": 64, "min": 24, "max": 160, "step": 1,
             "targets": [{"layer": "Name", "property": "font_size"}]},
            {"key": "length", "kind": "duration", "label": "Duration", "default": 5000, "min": 2000, "max": 30000},
        ],
        "composition": _lower_third_project(1920, 1080), "variants": {"9:16": _lower_third_project(1080, 1920)},
        "assets": {}, "fonts": {}, "preview": "preview.png", "author": "Cutroom examples", "source": "selection",
        "created": "2026-11-06 22:00:00", "updated": "2026-11-06 22:00:00",
    }
    steps = {
        "format": FORMAT, "version": VERSION, "id": "tpl-9a4d2e7c1b38", "name": "Numbered steps on a line",
        "use_when": "Explaining a process as steps along a line: each step pops in with a dot, a short label and "
                    "an optional picture, one after the other.",
        "tags": ["steps", "explainer", "process", "documentary"], "aspects": ["16:9"], "duration_ms": 6000,
        "parameters": [
            {"key": "title", "kind": "text", "label": "Title", "default": "How it works", "max_length": 80,
             "targets": [{"layer": "Title", "property": "text"}]},
            {"key": "accent", "kind": "color", "label": "Accent colour", "default": "#2358a8", "brand_role": "accent",
             "targets": [{"layer": "Line", "property": "color"}, {"layer": "Step dot", "property": "color"}]},
            {"key": "text_color", "kind": "color", "label": "Text colour", "default": "#ffffff", "brand_role": "text",
             "targets": [{"layer": "Title", "property": "color"}, {"layer": "Step text", "property": "color"}]},
            {"key": "logo", "kind": "image", "label": "Logo", "default": "", "brand_role": "logo",
             "targets": [{"layer": "Logo", "property": "path"}]},
            {"key": "size", "kind": "number", "label": "Title size", "default": 64, "min": 24, "max": 160, "step": 1,
             "targets": [{"layer": "Title", "property": "font_size"}]},
            {"key": "font", "kind": "font", "label": "Font", "default": "Segoe UI", "brand_role": "heading",
             "targets": [{"layer": "Title", "property": "font_family"}, {"layer": "Step text", "property": "font_family"}]},
            {"key": "length", "kind": "duration", "label": "Duration", "default": 6000, "min": 2000, "max": 60000},
            {"key": "steps", "kind": "repeater", "label": "Steps", "min_items": 1, "max_items": 12, "group": "Step",
             "spacing_ms": 1200, "offset": {"x": 320, "y": 0},
             "item": [{"key": "label", "kind": "text", "label": "Step text", "default": "Step", "max_length": 40,
                       "targets": [{"layer": "Step text", "property": "text"}]},
                      {"key": "picture", "kind": "image", "label": "Picture", "default": "",
                       "targets": [{"layer": "Step picture", "property": "path"}]}],
             "default": [{"label": "Record", "picture": ""}, {"label": "Cut", "picture": ""}, {"label": "Publish", "picture": ""}]},
        ],
        "composition": _numbered_steps_project(), "variants": {}, "assets": {}, "fonts": {}, "preview": "preview.png",
        "author": "Cutroom examples", "source": "selection",
        "created": "2026-11-06 22:00:00", "updated": "2026-11-06 22:00:00",
    }
    return [validate(lower_third), validate(steps)]


EXAMPLES: list[dict] = _examples()


def template_from_composition(name: str, composition: dict, *, use_when: str = "", tags=(),
                              source: str = "selection") -> dict:
    """A template declared from an editable composition (Save Selection as Template): each text layer's text,
    colour and font, each filled shape's colour, each picture layer's file and the duration become parameters,
    keyed by the layer's name (layers that share a name are left alone: a target must be unique). The composition
    is fitted to the nearest aspect's canvas when its shape is none of the four. Not yet in the library: validate
    or TemplateStore.save (which assigns the id and bundles the pictures) come next."""
    from composition_data import checked_project
    project = checked_project(deepcopy(composition))
    aspect = aspect_of(project.width, project.height)
    if not _shape_matches(project.width, project.height, aspect):
        _fit_project(project, *SHAPES[aspect])
    counts = {}
    for item in project.sources:
        counts[item.name] = counts.get(item.name, 0) + 1
    order = {track.id: index for index, track in enumerate(project.tracks)}
    ordered, seen = [], set()
    for clip in sorted(project.clips, key=lambda c: (order.get(c.track_id, 0), c.start_ms)):
        if clip.source_id not in seen and not clip.is_group:
            seen.add(clip.source_id)
            ordered.append(project.source(clip.source_id))
    used, parameters = set(), []

    def key_for(layer: str, suffix: str = "") -> str:
        base = re.sub(r"[^a-z0-9]+", "_", layer.casefold()).strip("_")[:24] or "layer"
        if not base[0].isalpha():
            base = "l_" + base
        candidate = f"{base}_{suffix}" if suffix else base
        number = 2
        while candidate in used:
            candidate = f"{base}_{suffix}_{number}" if suffix else f"{base}_{number}"
            number += 1
        used.add(candidate)
        return candidate

    def add(kind, layer, prop, default, label, suffix="", **extra):
        parameters.append({"key": key_for(layer, suffix), "kind": kind, "label": label, "default": default,
                           "targets": [{"layer": layer, "property": prop}], **extra})
    for item in ordered:
        if counts[item.name] != 1 or len(parameters) >= MAX_PARAMETERS - 1:
            continue
        graphic = item.graphic
        if item.media_type == "Graphic" and graphic is not None:
            if graphic.kind == "text":
                add("text", item.name, "text", graphic.text[:2000], f"Text - {item.name}", max_length=2000)
                add("color", item.name, "color", graphic.color.lower(), f"Text colour - {item.name}", "color")
                add("font", item.name, "font_family", graphic.font_family, f"Font - {item.name}", "font")
            elif graphic.kind in ("rectangle", "ellipse", "path") and graphic.fill_enabled:
                add("color", item.name, "color", graphic.color.lower(), f"Colour - {item.name}")
            elif graphic.kind == "image":
                add("image", item.name, "path", graphic.text, f"Picture - {item.name}")
        elif item.media_type == "Image":
            add("image", item.name, "path", item.path, f"Picture - {item.name}")
    duration = max(MIN_DURATION_MS, min(MAX_DURATION_MS, project.duration_ms))
    parameters.append({"key": key_for("duration"), "kind": "duration", "label": "Duration", "default": duration,
                       "min": MIN_DURATION_MS, "max": MAX_DURATION_MS})
    name = (name or project.name or "Template").strip()[:80]
    return {"format": FORMAT, "version": VERSION, "id": "", "name": name,
            "use_when": " ".join((use_when or f"{name}: a saved selection of layers from an edit.").split())[:400],
            "tags": [str(tag)[:32] for tag in tags][:MAX_TAGS], "aspects": [aspect], "duration_ms": duration,
            "parameters": parameters, "composition": project.to_dict(), "variants": {}, "assets": {}, "fonts": {},
            "preview": "preview.png", "author": "Cutroom", "source": source if source in SOURCES else "selection"}


def example_template(name: str) -> dict:
    """A deep copy of the example called ``name`` (its name or id)."""
    for template in EXAMPLES:
        if name in (template["name"], template["id"]):
            return deepcopy(template)
    raise TemplateError([f"No example template called '{name}' (the examples are {', '.join(t['name'] for t in EXAMPLES)})."])


# ----------------------------------------------------------------------------- previews
def _font_paths(template: dict) -> list[Path]:
    paths = []
    for record in template.get("fonts", {}).values():
        file = record.get("file", "") if isinstance(record, dict) else ""
        if file and Path(file).is_absolute() and Path(file).is_file():
            paths.append(Path(file))
    return paths


def render_preview(template: dict, values: dict | None, out_png, *, aspect: str = "", at_ms: int | None = None,
                   height: int = 270) -> Path:
    """One frame of an instance as a PNG of ``height`` pixels, through Cutroom's own renderer
    (media_engine.render_frame). The instance is made on the preview's own canvas (the same fit that places a
    template in a smaller sequence), so the renderer draws the small picture directly instead of a full frame
    scaled down; the template's bundled fonts (resolved paths) are registered first. Default time: the middle."""
    from media_engine import render_frame
    from project import Project
    fonts = _font_paths(template)
    if fonts:
        from brand_kit import register_fonts
        register_fonts(fonts)
    aspects = template.get("aspects") or ["16:9"]
    shape = SHAPES[aspect or aspects[0]] if (aspect or aspects[0]) in SHAPES else SHAPES["16:9"]
    height = max(16, int(height))
    width = max(16, round(height * shape[0] / shape[1]))
    width, height = width + width % 2, height + height % 2
    project = Project.from_dict(instantiate(template, values, aspect, size=(width, height)))
    position = project.duration_ms // 2 if at_ms is None else max(0, min(int(at_ms), max(0, project.duration_ms - 1)))
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    return Path(render_frame(project, position, out_png, overwrite=True))


# ----------------------------------------------------------------------------- the library
def _image_slots(template: dict):
    """Every place a picture path lives: (holder, key) pairs over the compositions, variants and image defaults."""
    projects = [template.get("composition")] + list(template.get("variants", {}).values())
    for data in projects:
        for source in (data or {}).get("sources", []):
            if not isinstance(source, dict):
                continue
            graphic = source.get("graphic")
            if source.get("media_type") == "Image":
                yield source, "path"
            elif isinstance(graphic, dict) and graphic.get("kind") == "image":
                yield graphic, "text"
    for parameter in template.get("parameters", []):
        if parameter.get("kind") == "image":
            yield parameter, "default"
        elif parameter.get("kind") == "repeater":
            image_keys = [item["key"] for item in parameter.get("item", []) if item.get("kind") == "image"]
            for item in parameter.get("item", []):
                if item.get("kind") == "image":
                    yield item, "default"
            for values in parameter.get("default", []):
                for key in image_keys:
                    if key in values:
                        yield values, key


def _rewrite_images(template: dict, function) -> None:
    for holder, key in _image_slots(template):
        value = holder.get(key)
        if isinstance(value, str):
            holder[key] = function(value)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, data: dict) -> None:
    """Write atomically (a temp file in the same folder, fsync, replace), like preset_store."""
    payload = json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


class TemplateStore:
    """The template library: <folder>/<id>/ with template.json, assets/, fonts/ and preview.png.

    ``kit_lookup`` (set by the window) answers a Brand Kit id with the resolved kit, so inserting a template in a
    project that applied a kit fills the brand roles."""

    def __init__(self, folder):
        self.root = Path(folder)
        self.kit_lookup = None
        self._no_preview: set[str] = set()  # Templates whose preview could not be rendered here (not retried).

    def seed_examples(self) -> list[str]:
        """A new library starts with the built-in examples (once: the ``.seeded`` marker is written afterwards, so
        an example the owner deleted stays deleted). Only template.json is written - the previews are rendered by
        ``ensure_previews`` when the Templates panel first lists the library. Returns the ids written."""
        marker = self.root / ".seeded"
        if marker.exists():
            return []
        written = []
        for example in EXAMPLES:
            folder = self.folder(example["id"])
            if folder.exists():
                continue
            data = validate(example)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "assets").mkdir(exist_ok=True)
            (folder / "fonts").mkdir(exist_ok=True)
            stamp = time.strftime(_STAMP)
            data["created"] = data.get("created") or stamp
            data["updated"] = stamp
            data["preview"] = "preview.png"
            _write_json(folder / "template.json", data)
            written.append(data["id"])
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(time.strftime(_STAMP), encoding="utf-8")
        return written

    def ensure_previews(self) -> list[str]:
        """Render preview.png for every template that has none (a seeded example, or a save made where the renderer
        was unavailable). A template whose preview fails here is not tried again by this store. Returns the ids
        rendered."""
        rendered = []
        for item in self.list():
            if item["preview"] or item["id"] in self._no_preview:
                continue
            target = self.folder(item["id"]) / "preview.png"
            self._render(item["id"], target)
            if target.is_file():
                rendered.append(item["id"])
            else:
                self._no_preview.add(item["id"])
        return rendered

    def folder(self, template_id: str) -> Path:
        if not isinstance(template_id, str) or not _ID.fullmatch(template_id):
            raise TemplateError([f"Unknown template id '{template_id}'."])
        return self.root / template_id

    def brand_kit(self, kit_id: str) -> dict | None:
        """The resolved Brand Kit for an id, when the window gave the library a way to find kits."""
        lookup = self.kit_lookup
        if not kit_id or lookup is None:
            return None
        try:
            return lookup(kit_id)
        except (OSError, ValueError):
            return None

    def _read(self, folder: Path) -> dict:
        path = folder / "template.json"
        try:
            if path.stat().st_size > MAX_JSON_BYTES:
                raise TemplateError([f"{path.name} of {folder.name} is larger than 2 MB."])
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise TemplateError([f"No template '{folder.name}' in the library (it may have been deleted)."]) from error
        except (OSError, ValueError) as error:
            raise TemplateError([f"The template '{folder.name}' cannot be read: {error}"]) from error
        if not isinstance(data, dict):
            raise TemplateError([f"The template '{folder.name}' is not a JSON object."])
        return data

    def _resolved(self, data: dict, folder: Path) -> dict:
        """A copy with the bundled files as absolute paths (what instantiation and rendering need)."""
        data = deepcopy(data)
        _rewrite_images(data, lambda path: str(folder / path) if path.startswith("assets/") else path)
        for record in data.get("fonts", {}).values():
            for key in ("file", "licence"):
                if record.get(key) and not Path(record[key]).is_absolute():
                    record[key] = str(folder / "fonts" / record[key])
        preview = folder / "preview.png"
        data["preview"] = str(preview) if preview.is_file() else ""
        return data

    def list(self) -> list[dict]:
        """Summaries of the templates on this PC, by name: id, name, use_when, tags, aspects, duration_ms, the
        parameters (key, kind, label, default and their ranges / items), preview (path or "") and updated."""
        result = []
        if not self.root.is_dir():
            return result
        for folder in sorted(self.root.iterdir()):
            if not folder.is_dir() or not _ID.fullmatch(folder.name) or not (folder / "template.json").is_file():
                continue
            try:
                data = self._read(folder)
            except TemplateError:
                continue  # A broken file is not offered; it stays on disk for the owner to look at.
            result.append(self._summary(data, folder))
        return sorted(result, key=lambda item: (item["name"].casefold(), item["id"]))

    @staticmethod
    def _summary(data: dict, folder: Path) -> dict:
        def brief(parameter):
            keep = ("key", "kind", "label", "default", "min", "max", "step", "min_items", "max_items", "brand_role")
            entry = {k: deepcopy(parameter[k]) for k in keep if k in parameter}
            if parameter.get("kind") == "repeater":
                entry["item"] = [brief(item) for item in parameter.get("item", []) if isinstance(item, dict)]
            return entry
        preview = folder / "preview.png"
        return {"id": folder.name, "name": str(data.get("name", "")), "use_when": str(data.get("use_when", "")),
                "tags": list(data.get("tags", []) or []), "aspects": list(data.get("aspects", []) or []),
                "duration_ms": data.get("duration_ms", 0),
                "parameters": [brief(p) for p in data.get("parameters", []) if isinstance(p, dict)],
                "preview": str(preview) if preview.is_file() else "", "updated": str(data.get("updated", ""))}

    def get(self, template_id: str) -> dict:
        """The full template, validated, with its assets, fonts and preview as absolute paths (a copy)."""
        folder = self.folder(template_id)
        data = validate(self._read(folder))
        data["id"] = template_id
        return self._resolved(data, folder)

    def save(self, template: dict, *, assets: dict | None = None, fonts: dict | None = None, preview=None) -> str:
        """Validate, assign an id when missing, copy the files in (``assets`` {name: path}, ``fonts`` {family:
        (font file, licence file)}, and every picture the composition or a default names by an absolute path),
        write template.json atomically and render preview.png when none is given. Returns the id."""
        data = validate(template)
        if not data["id"]:
            data["id"] = new_template_id()
        folder = self.folder(data["id"])
        assets_dir, fonts_dir = folder / "assets", folder / "fonts"
        assets_dir.mkdir(parents=True, exist_ok=True)
        fonts_dir.mkdir(parents=True, exist_ok=True)
        records = dict(data.get("assets", {}))
        sizes = {name: (assets_dir / name).stat().st_size for name in records if (assets_dir / name).is_file()}

        def bundle(path: Path, wanted: str = "") -> str:
            """Copy a picture into assets/ (once per content) and answer its asset name."""
            if not path.is_file():
                raise TemplateError([f"The picture {path} does not exist."])
            size = path.stat().st_size
            if size > MAX_IMAGE_BYTES:
                raise TemplateError([f"{path.name} is larger than 20 MB (the limit for one picture)."])
            try:
                if path.resolve().parent == assets_dir.resolve():
                    return path.name
            except OSError:
                pass
            digest = _sha256(path)
            for name, record in records.items():
                if record.get("sha256") == digest and (assets_dir / name).is_file():
                    return name
            name = wanted or path.name
            stem, suffix = Path(name).stem, Path(name).suffix
            counter = 2
            while (assets_dir / name).exists() and _sha256(assets_dir / name) != digest:
                name = f"{stem}-{counter}{suffix}"
                counter += 1
            if sum(sizes.values()) + size > MAX_TEMPLATE_BYTES:
                raise TemplateError(["The template's pictures are larger than 100 MB in all."])
            shutil.copyfile(path, assets_dir / name)
            records[name] = {"sha256": digest}
            sizes[name] = size
            return name
        for name, path in (assets or {}).items():
            if not _safe_name(name) or Path(name).suffix.lower() not in IMAGE_SUFFIXES:
                raise TemplateError([f"'{name}' is not a picture file name (assets are {', '.join(IMAGE_SUFFIXES)})."])
            bundle(Path(path), name)

        def rewrite(value: str) -> str:
            if not value or value.startswith("assets/"):
                return value
            path = Path(value)
            if path.is_absolute() and path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES:
                return "assets/" + bundle(path)
            return value
        _rewrite_images(data, rewrite)
        data["assets"] = records
        for family, record in dict(data.get("fonts", {})).items():
            for key in ("file", "licence"):
                path = Path(record[key])
                if path.is_absolute():
                    if not path.is_file():
                        raise TemplateError([f"The font {key} {path} of '{family}' does not exist."])
                    if path.resolve().parent != fonts_dir.resolve():
                        shutil.copyfile(path, fonts_dir / path.name)
                    record[key] = path.name
        for family, pair in (fonts or {}).items():
            font_path, licence_path = (Path(p) for p in pair)
            if font_path.suffix.lower() not in FONT_SUFFIXES or not font_path.is_file() or not licence_path.is_file():
                raise TemplateError([f"The font '{family}' needs an existing .ttf/.otf/.ttc file and its licence text."])
            shutil.copyfile(font_path, fonts_dir / font_path.name)
            shutil.copyfile(licence_path, fonts_dir / licence_path.name)
            data["fonts"][family] = {"file": font_path.name, "licence": licence_path.name}
        missing = [f"assets/{name}" for name in records if not (assets_dir / name).is_file()]
        if missing:
            raise TemplateError([f"The template lists {m}, which is not in its folder." for m in missing])
        stamp = time.strftime(_STAMP)
        data["updated"] = stamp
        data["created"] = data.get("created") or stamp
        data["preview"] = "preview.png"
        again = problems(data)
        if again:
            raise TemplateError(again)
        _write_json(folder / "template.json", data)
        target = folder / "preview.png"
        if preview is not None:
            preview = Path(preview)
            if preview.resolve() != target.resolve():
                shutil.copyfile(preview, target)
        else:
            self._render(data["id"], target)
        return data["id"]

    def _render(self, template_id: str, target: Path) -> None:
        """preview.png of a saved template; a renderer that is not available here (no FFmpeg, no Qt application)
        leaves the template without a preview rather than unsaved."""
        from media_engine import MediaError
        try:
            template = self.get(template_id)
            render_preview(template, defaults(template), target)
        except (TemplateError, MediaError, ValueError, OSError):
            if target.exists():
                target.unlink()

    def delete(self, template_id: str) -> None:
        """Take a template out of the library. Its folder stays (renamed template.json), so instances that show
        its pictures keep them; they remain ordinary editable compositions."""
        folder = self.folder(template_id)
        path = folder / "template.json"
        if not path.is_file():
            raise TemplateError([f"No template '{template_id}' in the library."])
        os.replace(path, folder / f"template.deleted-{time.strftime('%Y%m%d-%H%M%S')}.json")
        preview = folder / "preview.png"
        if preview.exists():
            preview.unlink()

    def export_zip(self, template_id: str, target) -> Path:
        """One .zip (template/...) with template.json, the pictures, the fonts with their licences and the preview."""
        folder = self.folder(template_id)
        data = validate(self._read(folder))
        data["id"] = template_id
        target = Path(target)
        if target.suffix.lower() != ".zip":
            target = target.with_suffix(".zip")
        target.parent.mkdir(parents=True, exist_ok=True)
        licences = "\n".join(f"- {family}: {record['file']} ({record['licence']})" for family, record in data["fonts"].items()) or "- none bundled"
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("template/template.json", json.dumps(data, indent=1, ensure_ascii=False))
            for name in data["assets"]:
                if (folder / "assets" / name).is_file():
                    bundle.write(folder / "assets" / name, f"template/assets/{name}")
            for record in data["fonts"].values():
                for key in ("file", "licence"):
                    if (folder / "fonts" / record[key]).is_file():
                        bundle.write(folder / "fonts" / record[key], f"template/fonts/{record[key]}")
            if (folder / "preview.png").is_file():
                bundle.write(folder / "preview.png", "template/preview.png")
            bundle.writestr("template/README.txt", f"Cutroom template: {data['name']} ({template_id})\n\n"
                                                   f"{data['use_when']}\n\nFonts and their licences:\n{licences}\n")
        return target

    def import_zip(self, path) -> str:
        """A template from an exported .zip, as a new entry (an id already here gets a new one). Only
        template/template.json, preview.png, assets/<file> and fonts/<file> are taken; no folder escapes, and the
        size limits of the format apply to what is actually extracted. Returns the id."""
        try:
            bundle = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as error:
            raise TemplateError(["This file is not a readable .zip."]) from error
        with bundle:
            members = [info for info in bundle.infolist() if not info.is_dir()]
            prefix = "template/"
            entries = {}
            for info in members:
                name = info.filename
                relative = Path(name[len(prefix):]) if name.startswith(prefix) else None
                if (relative is None or relative.is_absolute() or ".." in relative.parts or not relative.parts
                        or "\\" in name or name.startswith("/") or ":" in name):
                    raise TemplateError([f"The .zip contains an unsafe file path: {name}"])
                parts = relative.parts
                if len(parts) == 1 and parts[0] in ("template.json", "preview.png", "README.txt"):
                    entries[parts[0]] = info
                elif len(parts) == 2 and parts[0] in ("assets", "fonts") and _safe_name(parts[1]):
                    limit = MAX_IMAGE_BYTES if parts[0] == "assets" else MAX_TEMPLATE_BYTES
                    if info.file_size > limit:
                        raise TemplateError([f"{name} is larger than the format allows."])
                    entries[f"{parts[0]}/{parts[1]}"] = info
                else:
                    raise TemplateError([f"The .zip contains an unsafe file path: {name}"])
            if "template.json" not in entries:
                raise TemplateError(["This .zip does not hold a Cutroom template (template/template.json)."])
            if sum(info.file_size for info in entries.values()) > MAX_TEMPLATE_BYTES:
                raise TemplateError(["This template's files are larger than 100 MB."])
            raw = self._capped(bundle, entries["template.json"], MAX_JSON_BYTES)
            try:
                template = validate(json.loads(raw.decode("utf-8")))
            except ValueError as error:
                raise TemplateError([f"template.json: {error}"] if not isinstance(error, TemplateError) else error.problems) from error
            if not template["id"] or self.folder(template["id"]).exists():
                template["id"] = new_template_id()  # Never overwrite a template on this PC.
            folder = self.folder(template["id"])
            for key, info in entries.items():
                if key in ("template.json", "README.txt"):
                    continue
                target = folder / key
                target.parent.mkdir(parents=True, exist_ok=True)
                limit = MAX_IMAGE_BYTES if key.startswith("assets/") else MAX_TEMPLATE_BYTES
                target.write_bytes(self._capped(bundle, info, limit))
        missing = [f"assets/{name}" for name in template["assets"] if not (folder / "assets" / name).is_file()]
        missing += [f"fonts/{record[key]}" for record in template["fonts"].values() for key in ("file", "licence")
                    if not (folder / "fonts" / record[key]).is_file()]
        if missing:
            shutil.rmtree(folder, ignore_errors=True)
            raise TemplateError([f"The template's .zip is missing {len(missing)} of its files ({missing[0]})."])
        template["source"] = "import"
        preview = folder / "preview.png"
        return self.save(template, preview=preview if preview.is_file() else None)

    @staticmethod
    def _capped(bundle, info, limit: int) -> bytes:
        """The member's bytes, refusing more than ``limit`` whatever the header declares."""
        with bundle.open(info) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise TemplateError([f"{info.filename} is larger than the format allows."])
        return data


class MemoryTemplateStore:
    """A template library kept in memory for one run: what a generator (chart, counter, callout, kinetic type) gives
    an Editor that has none (a script or a headless Editor), so the instance can be placed and its values changed
    later. The same calls as TemplateStore's that the Editor uses (get, save, list, delete); nothing is written to
    disk and no preview is drawn."""

    def __init__(self):
        self._templates: dict[str, dict] = {}

    def get(self, template_id: str) -> dict:
        if template_id not in self._templates:
            raise TemplateError([f"No template '{template_id}' in the library."])
        return deepcopy(self._templates[template_id])

    def save(self, template: dict, *, assets: dict | None = None, fonts: dict | None = None, preview=None) -> str:
        if assets or fonts:
            raise TemplateError(["A library kept in memory holds no pictures or font files; open the template "
                                 "library to save this template."])
        data = validate(deepcopy(template))
        if not data["id"]:
            data["id"] = new_template_id()
        self._templates[data["id"]] = data
        return data["id"]

    def list(self) -> list[dict]:
        return sorted(({"id": data["id"], "name": data.get("name", ""), "use_when": data.get("use_when", ""),
                        "tags": list(data.get("tags", [])), "aspects": list(data.get("aspects", [])),
                        "duration_ms": data.get("duration_ms", 0), "parameters": deepcopy(data["parameters"]),
                        "preview": "", "updated": ""} for data in self._templates.values()),
                      key=lambda item: (item["name"].casefold(), item["id"]))

    def delete(self, template_id: str) -> None:
        if self._templates.pop(template_id, None) is None:
            raise TemplateError([f"No template '{template_id}' in the library."])


__all__ = ["ASPECTS", "BRAND_ROLES", "EXAMPLES", "FORMAT", "FORMAT_SPEC", "KIND_PROPERTIES", "PARAMETER_KINDS",
           "SHAPES", "TARGET_PROPERTIES", "MemoryTemplateStore", "TemplateError", "TemplateStore", "VERSION",
           "aspect_of", "bind_brand_kit",
           "check_values", "defaults", "example_template", "instance_record", "instantiate", "new_template_id",
           "problems", "prompt_text", "render_preview", "template_from_composition", "validate"]
