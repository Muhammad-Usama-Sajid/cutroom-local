"""Data-only effect packages (.cutroomfx), parameter links and baked expressions (plan v2 Phase C "Data-only effect
packages and baked expressions").

A PACKAGE is a versioned, schema-checked data file - a JSON text, or a zip holding ``package.json`` and an optional
``preview.png`` - and never code. It declares one or more COMPOSITE effects or transitions built only from
Cutroom's own effect kinds (effects.EFFECT_SPECS): a stack of layers with fixed values, keyframes in normalised time
0..1 (0 = the clip's start, 1 = its end; a transition's span for a transition), expressions, and NAMED CONTROLS
("Strength" 0-100) that map onto several layer parameters with a linear or eased mapping:

    {"format": "cutroom-effect-package", "format_version": 1, "id": "studio.soft-glow", "name": "Soft glow",
     "author": "...", "licence": "CC-BY-4.0", "version": "1.0.0", "description": "...",
     "effects": [{"id": "pulse", "name": "Glow Pulse", "type": "effect" | "transition", "duration_ms": 1000,
                  "layers": [{"kind": "glow", "enabled": true, "params": {"intensity": 0.6},
                              "keyframes": {"param": [{"t": 0.0, "value": 1.0, "interpolation": "linear"}]},
                              "expressions": {"param": "strength / 100 * (0.5 + 0.5 * sin(t * 6))"}}],
                  "controls": [{"name": "Strength", "min": 0, "max": 100, "default": 50,
                                "targets": [{"layer": 0, "param": "radius", "from": 0, "to": 12,
                                             "curve": "linear" | "ease_in" | "ease_out" | "smooth"}]}]}]}

Files are untrusted: size and count caps, no unknown keys, no NaN, only known effect kinds (and not the LUT, which
names a file, nor Subject Isolation, which needs a person mask), values inside each parameter's range, expressions
read by expressions.py's own parser. A package for a newer format says it needs a newer Cutroom.

Applying a package entry puts its layers on the clip as ordinary effects (one undo). Each layer effect remembers the
package on ``Effect.rig`` ({"package": {...}, "controls": {...}, "expressions": {...}}); layer 0 keeps the entry's
definition, so the Effect Controls can show the named controls and re-bake when they change even after the package
is uninstalled.

A LINK makes a parameter follow another value: another effect's parameter (same clip or another clip) or a clip's
sound level, times ``scale`` plus ``offset``, ``delay_frames`` later. An EXPRESSION is a formula of t, f, v and the
named controls. Both are BAKED into plain keyframes on the frame grid (as motion_expressions does): the renderer, the
live preview and the export see keyframes only; nothing is evaluated at render time. The link and the expression are
stored on the effect (``rig["expressions"][parameter]``) so they can be edited and baked again.
"""

from __future__ import annotations

from copy import deepcopy
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import tempfile
from uuid import uuid4
import zipfile

from effects import (
    EFFECT_SPECS, INTERPOLATIONS, MAX_EFFECTS, Effect, Keyframe, effect_value, new_effect, validate_effect,
)
from expressions import ExpressionError, bake, control_name, parse

PACKAGE_FORMAT = "cutroom-effect-package"
FORMAT_VERSION = 1
EXTENSION = ".cutroomfx"
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_JSON_BYTES = 1024 * 1024
MAX_UNPACKED_BYTES = 3 * 1024 * 1024
MAX_PREVIEW_BYTES = 1024 * 1024
MAX_ENTRIES = 50
MAX_LAYERS = 16
MAX_CONTROLS = 8
MAX_TARGETS = 16
MAX_KEYS = 1000
MAX_DEPTH = 12  # A keyframe curve sits 10 levels deep.
MAX_INSTALLED = 500
MAX_RIG_BYTES = 256 * 1024
MAX_TRANSITION_MS = 600_000
NOT_IN_PACKAGES = {"lut": "a LUT names a file on one PC", "subject": "Subject Isolation needs a person mask",
                   "blur_object": "Blur Object needs the clip's own mask",
                   "recolour_object": "Recolour Object needs the clip's own mask"}
CURVES = ("linear", "ease_in", "ease_out", "smooth")
TYPES = ("effect", "transition")
EDGES = ("in", "out")
LINK_SOURCES = ("effect", "audio")
_PACKAGE_ID = re.compile(r"[a-z0-9][a-z0-9._-]{2,63}")
_ENTRY_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_VERSION = re.compile(r"\d{1,4}(?:\.\d{1,4}){0,2}")
_IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,128}")
_PNG = b"\x89PNG\r\n\x1a\n"


class PackageError(ValueError):
    """A package that cannot be read, installed or applied; the message is in plain words."""


# ----- small checks
def _text(value, label: str, limit: int, *, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()) or len(value) > limit:
        raise PackageError(f"The package's {label} must be text of at most {limit} characters.")
    if any(ord(char) < 32 and char not in "\n\t" for char in value):
        raise PackageError(f"The package's {label} has control characters.")
    return value.strip()


def _number(value, label: str, low: float = -1e9, high: float = 1e9) -> float:
    if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
        raise PackageError(f"{label} must be a number between {low:g} and {high:g}.")
    return value


def _keys(data: dict, allowed: set, label: str) -> None:
    if not isinstance(data, dict):
        raise PackageError(f"The package's {label} must be a set of named values.")
    extra = set(data) - allowed
    if extra:
        raise PackageError(f"The package's {label} has unknown fields: {', '.join(sorted(map(str, extra))[:5])}.")


def _depth(value) -> int:
    deepest, stack = 0, [(value, 1)]
    while stack:
        item, depth = stack.pop()
        deepest = max(deepest, depth)
        if depth > MAX_DEPTH + 1:
            break
        if isinstance(item, dict):
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, depth + 1) for child in item)
    return deepest


def load_json(raw: bytes):
    """Package JSON from bytes: UTF-8, at most MAX_JSON_BYTES, no NaN / Infinity, at most MAX_DEPTH levels deep."""
    if len(raw) > MAX_JSON_BYTES:
        raise PackageError("The package's description file is too large (at most 1 MB).")

    def refuse(constant):
        raise PackageError(f"The package has '{constant}', which is not a number.")
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=refuse)
    except RecursionError:
        raise PackageError("The package is nested too deeply.") from None
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PackageError(f"The package is not readable JSON text ({error.__class__.__name__}).") from None
    if _depth(data) > MAX_DEPTH:
        raise PackageError("The package is nested too deeply.")
    return data


# ----- validation
def _control_target_ok(layer: dict, param: str) -> None:
    spec = EFFECT_SPECS[layer["kind"]]
    if param not in spec["ranges"]:
        raise PackageError(f"A control cannot drive {layer['kind']}.{param}: only number values can be controlled.")
    if param in layer["keyframes"] or param in layer["expressions"]:
        raise PackageError(f"A control cannot drive the animated value {layer['kind']}.{param}; use the control's "
                           "name in an expression instead.")


def validate_layer(layer, index: int) -> dict:
    """One layer of a composite: an existing effect kind with its values, normalised keyframes and expressions."""
    _keys(layer, {"kind", "enabled", "params", "keyframes", "expressions"}, f"layer {index + 1}")
    kind = layer.get("kind")
    if not isinstance(kind, str) or kind not in EFFECT_SPECS:
        shown = kind[:40] if isinstance(kind, str) else type(kind).__name__
        raise PackageError(f"Layer {index + 1} uses '{shown}', which is not an effect this Cutroom has.")
    if kind in NOT_IN_PACKAGES:
        raise PackageError(f"Layer {index + 1}: a package cannot hold this effect ({NOT_IN_PACKAGES[kind]}).")
    enabled = layer.get("enabled", True)
    if type(enabled) is not bool:
        raise PackageError(f"Layer {index + 1}: 'enabled' must be true or false.")
    params = layer.get("params", {})
    if not isinstance(params, dict):
        raise PackageError(f"Layer {index + 1}: 'params' must be a set of named values.")
    keyframes_in = layer.get("keyframes", {})
    _keys(keyframes_in, set(EFFECT_SPECS[kind]["animatable"]), f"layer {index + 1} keyframes")
    keyframes, trial_keys = {}, {}
    for name, keys in keyframes_in.items():
        if not isinstance(keys, list) or not keys or len(keys) > MAX_KEYS:
            raise PackageError(f"Layer {index + 1}: {name} needs 1 to {MAX_KEYS} keyframes.")
        normal = []
        for key in keys:
            _keys(key, {"t", "value", "interpolation", "curve"}, f"layer {index + 1} keyframe")
            entry = {"t": round(_number(key.get("t"), "A keyframe time 't'", 0.0, 1.0), 6), "value": key.get("value"),
                     "interpolation": key.get("interpolation", "linear"),
                     "curve": key.get("curve", [.25, .1, .25, 1.0])}
            if entry["interpolation"] not in INTERPOLATIONS:
                raise PackageError(f"Layer {index + 1}: unknown keyframe interpolation.")
            normal.append(entry)
        keyframes[name] = normal
        trial_keys[name] = [Keyframe(round(item["t"] * 1_000_000), item["value"], item["interpolation"],
                                     list(item["curve"]) if isinstance(item["curve"], list) else item["curve"])
                            for item in normal]
    expressions = layer.get("expressions", {})
    _keys(expressions, set(EFFECT_SPECS[kind]["animatable"]), f"layer {index + 1} expressions")
    for name, text in expressions.items():
        if not isinstance(text, str):
            raise PackageError(f"Layer {index + 1}: the expression for {name} must be text.")
        if name in keyframes:
            raise PackageError(f"Layer {index + 1}: {name} has both keyframes and an expression; keep one.")
    try:
        validate_effect(Effect("package-check", kind, enabled, deepcopy(params), trial_keys))
    except ValueError as error:
        raise PackageError(f"Layer {index + 1} ({kind}): {error}") from None
    return {"kind": kind, "enabled": enabled, "params": deepcopy(params), "keyframes": deepcopy(keyframes),
            "expressions": dict(expressions)}


def validate_entry(entry) -> dict:
    """One composite effect or transition of a package (also the ``definition`` an applied layer 0 keeps)."""
    _keys(entry, {"id", "name", "type", "description", "duration_ms", "layers", "controls"}, "effect entry")
    ident = entry.get("id")
    if not isinstance(ident, str) or not _ENTRY_ID.fullmatch(ident):
        raise PackageError("An effect's id must be 1 to 64 lower-case letters, digits, '-' or '_'.")
    kind = entry.get("type", "effect")
    if kind not in TYPES:
        raise PackageError("An entry's type must be 'effect' or 'transition'.")
    duration = 0
    if kind == "transition":
        duration = entry.get("duration_ms", 1000)
        if type(duration) is not int or not 1 <= duration <= MAX_TRANSITION_MS:
            raise PackageError("A transition's duration_ms must be a whole number from 1 to 600000.")
    layers_in = entry.get("layers")
    if not isinstance(layers_in, list) or not 1 <= len(layers_in) <= MAX_LAYERS:
        raise PackageError(f"An effect needs 1 to {MAX_LAYERS} layers.")
    layers = [validate_layer(layer, index) for index, layer in enumerate(layers_in)]
    controls_in = entry.get("controls", [])
    if not isinstance(controls_in, list) or len(controls_in) > MAX_CONTROLS:
        raise PackageError(f"An effect can have at most {MAX_CONTROLS} named controls.")
    controls, seen = [], set()
    for control in controls_in:
        _keys(control, {"name", "min", "max", "default", "targets"}, "control")
        name = _text(control.get("name"), "control name", 40)
        if control_name(name) in seen or control_name(name) in ("t", "f", "v"):
            raise PackageError(f"Two controls are called '{name}' (or the name is t, f or v).")
        seen.add(control_name(name))
        low = _number(control.get("min", 0), "A control's min")
        high = _number(control.get("max", 100), "A control's max")
        if not low < high:
            raise PackageError(f"Control '{name}': min must be below max.")
        default = _number(control.get("default", low), f"Control '{name}' default", low, high)
        targets_in = control.get("targets", [])
        if not isinstance(targets_in, list) or not 1 <= len(targets_in) <= MAX_TARGETS:
            raise PackageError(f"Control '{name}' needs 1 to {MAX_TARGETS} targets.")
        targets = []
        for target in targets_in:
            _keys(target, {"layer", "param", "from", "to", "curve"}, "control target")
            layer_index = target.get("layer")
            if type(layer_index) is not int or not 0 <= layer_index < len(layers):
                raise PackageError(f"Control '{name}' names a layer the effect does not have.")
            layer, param = layers[layer_index], target.get("param")
            if not isinstance(param, str):
                raise PackageError(f"Control '{name}': 'param' must be a parameter name.")
            _control_target_ok(layer, param)
            bounds = EFFECT_SPECS[layer["kind"]]["ranges"][param]
            start = _number(target.get("from"), f"Control '{name}' 'from'", *bounds)
            end = _number(target.get("to"), f"Control '{name}' 'to'", *bounds)
            curve = target.get("curve", "linear")
            if curve not in CURVES:
                raise PackageError(f"Control '{name}': the curve must be one of {', '.join(CURVES)}.")
            targets.append({"layer": layer_index, "param": param, "from": start, "to": end, "curve": curve})
        controls.append({"name": name, "min": low, "max": high, "default": default, "targets": targets})
    names = {control_name(control["name"]) for control in controls}
    for index, layer in enumerate(layers):
        for param, text in layer["expressions"].items():
            try:
                parse(text, names)
            except ExpressionError as error:
                raise PackageError(f"Layer {index + 1}, {param}: {error}") from None
    return {"id": ident, "name": _text(entry.get("name"), "effect name", 100),
            "type": kind, "description": _text(entry.get("description"), "description", 1000, required=False),
            "duration_ms": duration, "layers": layers, "controls": controls}


def validate_package(data) -> dict:
    """The package checked and normalised; PackageError in plain words for anything wrong."""
    if not isinstance(data, dict) or data.get("format") != PACKAGE_FORMAT:
        raise PackageError("This is not a Cutroom effect package.")
    version = data.get("format_version")
    if type(version) is not int or version < 1:
        raise PackageError("The package's format version is missing or wrong.")
    if version > FORMAT_VERSION:
        raise PackageError(f"This package needs a newer Cutroom (package format {version}; this Cutroom reads format "
                           f"{FORMAT_VERSION}).")
    _keys(data, {"format", "format_version", "id", "name", "author", "licence", "version", "description",
                 "effects"}, "top level")
    ident = data.get("id")
    if not isinstance(ident, str) or not _PACKAGE_ID.fullmatch(ident):
        raise PackageError("The package id must be 3 to 64 lower-case letters, digits, '.', '-' or '_'.")
    package_version = data.get("version", "1.0")
    if not isinstance(package_version, str) or not _VERSION.fullmatch(package_version):
        raise PackageError("The package version must look like 1, 1.2 or 1.2.3.")
    entries = data.get("effects")
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_ENTRIES:
        raise PackageError(f"A package holds 1 to {MAX_ENTRIES} effects.")
    checked = [validate_entry(entry) for entry in entries]
    if len({entry["id"] for entry in checked}) != len(checked):
        raise PackageError("Two effects in the package have the same id.")
    return {"format": PACKAGE_FORMAT, "format_version": FORMAT_VERSION, "id": ident,
            "name": _text(data.get("name"), "name", 100), "author": _text(data.get("author"), "author", 100,
                                                                           required=False),
            "licence": _text(data.get("licence"), "licence", 100, required=False), "version": package_version,
            "description": _text(data.get("description"), "description", 2000, required=False), "effects": checked}


def read_package(path) -> tuple[dict, bytes | None]:
    """(the validated package, its preview PNG or None) from a .cutroomfx file: JSON text or a zip."""
    path = Path(path)
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise PackageError("The package file is too large (at most 2 MB).")
        raw = path.read_bytes()
    except OSError as error:
        raise PackageError(f"The package file could not be read: {error.strerror or error}.") from None
    preview = None
    if raw[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                infos = archive.infolist()
                names = [info.filename for info in infos]
                if len(infos) > 2 or set(names) - {"package.json", "preview.png"} or len(set(names)) != len(names):
                    raise PackageError("The package zip may hold only package.json and preview.png.")
                if "package.json" not in names:
                    raise PackageError("The package zip has no package.json.")
                if sum(info.file_size for info in infos) > MAX_UNPACKED_BYTES:
                    raise PackageError("The package unpacks to too much data.")
                text = archive.read("package.json")
                if "preview.png" in names:
                    preview = archive.read("preview.png")
        except zipfile.BadZipFile:
            raise PackageError("The package zip is damaged.") from None
        if preview is not None and (len(preview) > MAX_PREVIEW_BYTES or not preview.startswith(_PNG)):
            raise PackageError("The package's preview must be a PNG picture of at most 1 MB.")
    else:
        text = raw
    return validate_package(load_json(text)), preview


def write_package(data: dict, path, preview: bytes | None = None) -> Path:
    """Write a package (checked first) as JSON text, or as a zip when a preview PNG is given."""
    package = validate_package(data)
    path = Path(path)
    text = json.dumps(package, indent=1, ensure_ascii=False).encode("utf-8")
    if preview is not None and (len(preview) > MAX_PREVIEW_BYTES or not preview.startswith(_PNG)):
        raise PackageError("The preview must be a PNG picture of at most 1 MB.")
    if preview is None:
        content = text
    else:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("package.json", text)
            archive.writestr("preview.png", preview)
        content = buffer.getvalue()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".package-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        os.replace(temporary, path)
    except OSError:
        Path(temporary).unlink(missing_ok=True)
        raise
    return path


# ----- the installed packages
# Cutroom's own starter package: built into every package library (PackageStore.packages lists it unless a package
# with its id is installed), so a new library is not empty and command examples and agents (the MCP server's dry
# runs) find a package to apply without the window and without writing to the owner's library.
EXAMPLE_PACKAGE = {
    "format": PACKAGE_FORMAT, "format_version": FORMAT_VERSION, "id": "cutroom.starter", "name": "Cutroom starter",
    "author": "Cutroom Local", "licence": "CC0-1.0", "version": "1.0.0",
    "description": "Cutroom's own example package: a soft blur with a slow zoom and a pulse.",
    "effects": [{"id": "soft-pulse", "name": "Soft Pulse", "type": "effect",
                 "description": "A soft blur, a slow zoom and a gentle opacity pulse. Strength sets the blur and the "
                                "pulse.",
                 "layers": [
                     {"kind": "blur", "params": {"radius": 2.0}},
                     {"kind": "transform", "params": {"scale": 1.0},
                      "keyframes": {"scale": [{"t": 0.0, "value": 1.0}, {"t": 1.0, "value": 1.1}]},
                      "expressions": {"opacity": "clamp(0.5 + strength / 200 * sin(t * 6), 0, 1)"}}],
                 "controls": [{"name": "Strength", "min": 0, "max": 100, "default": 50,
                               "targets": [{"layer": 0, "param": "radius", "from": 0, "to": 10}]}]}]}


class PackageStore:
    """Installed packages: ``<folder>/<package id>/package.json`` (+ preview.png). Installing again replaces."""

    def __init__(self, folder) -> None:
        self.folder = Path(folder)


    def install(self, path) -> dict:
        package, preview = read_package(path)
        target = self.folder / package["id"]
        if not target.exists() and len(self.packages()) >= MAX_INSTALLED:
            raise PackageError(f"At most {MAX_INSTALLED} packages can be installed.")
        self.folder.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=self.folder, prefix=".install-"))
        try:
            (staging / "package.json").write_text(json.dumps(package, indent=1, ensure_ascii=False), encoding="utf-8")
            if preview is not None:
                (staging / "preview.png").write_bytes(preview)
            if target.exists():
                shutil.rmtree(target)
            os.replace(staging, target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        return package

    def packages(self) -> list[dict]:
        found = []
        for child in sorted(self.folder.iterdir()) if self.folder.is_dir() else ():
            if child.name.startswith(".") or not (child / "package.json").is_file():
                continue
            try:
                found.append(validate_package(load_json((child / "package.json").read_bytes())))
            except (OSError, ValueError):
                continue  # A damaged folder is left out, never fatal.
        if all(package["id"] != EXAMPLE_PACKAGE["id"] for package in found):
            found.append(validate_package(EXAMPLE_PACKAGE))  # Built in: nothing is written to the library.
        return sorted(found, key=lambda package: package["name"].lower())

    def entry(self, key: str) -> tuple[dict, dict]:
        """(package, entry) for ``"<package id>/<effect id>"``."""
        package_id, _, entry_id = str(key).partition("/")
        for package in self.packages():
            if package["id"] == package_id:
                for entry in package["effects"]:
                    if entry["id"] == entry_id:
                        return package, entry
        raise PackageError("That package effect is not installed. Install its package first (Effects & Presets > "
                           "Packages > Install Package...).")

    def preview_path(self, package_id: str) -> Path | None:
        path = self.folder / package_id / "preview.png"
        return path if path.is_file() else None

    def remove(self, package_id: str) -> None:
        if _PACKAGE_ID.fullmatch(str(package_id)):
            shutil.rmtree(self.folder / package_id, ignore_errors=True)


# ----- named controls and building the layers
def _curve(curve: str, amount: float) -> float:
    if curve == "ease_in":
        return amount * amount
    if curve == "ease_out":
        return 1 - (1 - amount) ** 2
    if curve == "smooth":
        return amount * amount * (3 - 2 * amount)
    return amount


def control_values(entry: dict, values: dict | None) -> dict:
    """Every control's value by name: the given ones (checked against the control's range) or the default."""
    values = dict(values or {})
    known = {control["name"]: control for control in entry["controls"]}
    unknown = set(values) - set(known)
    if unknown:
        raise PackageError(f"'{sorted(map(str, unknown))[0]}' is not a control of {entry['name']}.")
    result = {}
    for name, control in known.items():
        value = values.get(name, control["default"])
        _number(value, f"{name}", control["min"], control["max"])
        result[name] = value
    return result


def mapped_values(entry: dict, values: dict) -> dict:
    """{(layer, param): value} the named controls set (linear or eased between each target's from and to)."""
    result = {}
    for control in entry["controls"]:
        amount = (values[control["name"]] - control["min"]) / (control["max"] - control["min"])
        amount = max(0.0, min(1.0, amount))
        for target in control["targets"]:
            value = target["from"] + (target["to"] - target["from"]) * _curve(target["curve"], amount)
            low, high = EFFECT_SPECS[target_kind(entry, target)]["ranges"][target["param"]]
            result[(target["layer"], target["param"])] = round(max(low, min(high, value)), 6)
    return result


def target_kind(entry: dict, target: dict) -> str:
    return entry["layers"][target["layer"]]["kind"]


def build_layers(entry: dict, values: dict, *, start_ms: int, length_ms: int, fps, end_ms: int) -> list[Effect]:
    """The entry's layers as new effects: values, mapped controls, keyframes placed on [start, start + length] of the
    effect clock and expressions baked on the frame grid. ``end_ms`` is the clip's effect-clock end (Fade's end).
    Each effect's ``rig`` has "controls" and "expressions"; the caller adds "package"."""
    mapped = mapped_values(entry, values)
    effects = []
    for index, layer in enumerate(entry["layers"]):
        effect = new_effect(layer["kind"])
        effect.enabled = layer["enabled"]
        effect.params.update(deepcopy(layer["params"]))
        for (layer_index, param), value in mapped.items():
            if layer_index == index:
                effect.params[param] = value
        if layer["kind"] == "fade":
            effect.params["end_ms"] = end_ms
        for param, keys in layer["keyframes"].items():
            placed = {}
            for key in keys:
                time_ms = start_ms + round(key["t"] * length_ms)
                placed[time_ms] = Keyframe(time_ms, key["value"], key["interpolation"], list(key["curve"]))
            effect.keyframes[param] = [placed[time] for time in sorted(placed)]
        records = {}
        for param, text in layer["expressions"].items():
            low, high = EFFECT_SPECS[layer["kind"]]["ranges"][param]
            pairs = bake(text, start_ms=start_ms, duration_ms=length_ms, fps=fps, low=low, high=high, controls=values)
            effect.keyframes[param] = [Keyframe(time, value, "linear") for time, value in pairs]
            records[param] = {"expression": text, "link": None, "span": [start_ms, length_ms]}
        effect.rig = {"controls": dict(values), "expressions": records}
        validate_effect(effect)
        effects.append(effect)
    return effects


def package_from_effects(effects, *, duration_ms: int, offset_ms: int = 0, package_id: str, name: str,
                         effect_id: str = "effect", effect_name: str = "", author: str = "", licence: str = "",
                         version: str = "1.0", description: str = "", controls=()) -> dict:
    """A package with ONE composite effect made from a clip's effect stack (Save as Effect Package...).

    ``controls``: [{"layer": index, "param": name, "name": "Label"}] - each becomes a named control over the
    parameter's whole range, starting at its current value. Keyframes are stored in normalised clip time; a stored
    expression without a link stays an expression (a linked one is kept as its baked keyframes)."""
    if not 0 < duration_ms:
        raise PackageError("The clip has no length.")
    if not effects:
        raise PackageError("The clip has no effects to save.")
    layers = []
    for effect in effects:
        if effect.kind in NOT_IN_PACKAGES:
            raise PackageError(f"This clip's {EFFECT_SPECS[effect.kind]['label']} cannot go into a package "
                               f"({NOT_IN_PACKAGES[effect.kind]}). Switch it off or remove it first.")
        params = deepcopy(effect.params)
        params.pop("end_ms", None) if effect.kind == "fade" else None
        expressions = {param: record["expression"]
                       for param, record in ((effect.rig or {}).get("expressions") or {}).items()
                       if not record.get("link")}
        keyframes = {}
        for param, keys in effect.keyframes.items():
            if param in expressions:
                continue
            placed = {}
            for key in keys:
                t = round(max(0.0, min(1.0, (key.time_ms - offset_ms) / duration_ms)), 6)
                placed[t] = {"t": t, "value": key.value, "interpolation": key.interpolation, "curve": list(key.curve)}
            keyframes[param] = [placed[t] for t in sorted(placed)]
        layers.append({"kind": effect.kind, "enabled": effect.enabled, "params": params, "keyframes": keyframes,
                       "expressions": expressions})
    chosen = []
    for item in controls:
        layer_index, param = item["layer"], item["param"]
        if not 0 <= layer_index < len(layers):
            raise PackageError("A control names an effect the clip does not have.")
        layer = layers[layer_index]
        _control_target_ok(layer, param)
        low, high = EFFECT_SPECS[layer["kind"]]["ranges"][param]
        current = layer["params"].get(param, EFFECT_SPECS[layer["kind"]]["defaults"][param])
        chosen.append({"name": item.get("name") or param, "min": low, "max": high, "default": current,
                       "targets": [{"layer": layer_index, "param": param, "from": low, "to": high, "curve": "linear"}]})
    data = {"format": PACKAGE_FORMAT, "format_version": FORMAT_VERSION, "id": package_id, "name": name,
            "author": author, "licence": licence, "version": version, "description": description,
            "effects": [{"id": effect_id, "name": effect_name or name, "type": "effect", "layers": layers,
                         "controls": chosen}]}
    return validate_package(data)


# ----- the rig stored on an effect (effects.validate_effect calls validate_rig)
def validate_link(link) -> None:
    if not isinstance(link, dict) or set(link) - {"source", "clip_id", "effect_id", "parameter", "scale", "offset",
                                                  "delay_frames"}:
        raise ValueError("Invalid parameter link.")
    if link.get("source") not in LINK_SOURCES:
        raise ValueError("A link follows another effect's value or a clip's sound level.")
    if not isinstance(link.get("clip_id"), str) or not _IDENTIFIER.fullmatch(link["clip_id"]):
        raise ValueError("A link needs the clip it follows.")
    if link["source"] == "effect":
        if not isinstance(link.get("effect_id"), str) or not _IDENTIFIER.fullmatch(link["effect_id"]):
            raise ValueError("A link needs the effect it follows.")
        if not isinstance(link.get("parameter"), str) or len(link["parameter"]) > 64:
            raise ValueError("A link needs the value it follows.")
    for name in ("scale", "offset"):
        value = link.get(name, 1.0 if name == "scale" else 0.0)
        if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e6:
            raise ValueError(f"The link's {name} must be a number between -1000000 and 1000000.")
    delay = link.get("delay_frames", 0)
    if type(delay) is not int or not -100_000 <= delay <= 100_000:
        raise ValueError("The link's delay must be a whole number of frames.")


def validate_rig(rig, kind: str) -> None:
    """The package / control / expression data an effect keeps (``Effect.rig``)."""
    if not isinstance(rig, dict) or set(rig) - {"package", "controls", "expressions"}:
        raise ValueError("Invalid effect package or expression data.")
    try:
        size = len(json.dumps(rig))
    except (TypeError, ValueError):
        raise ValueError("Invalid effect package or expression data.") from None
    if size > MAX_RIG_BYTES:
        raise ValueError("The effect's package or expression data is too large.")
    controls = rig.get("controls", {})
    if not isinstance(controls, dict) or len(controls) > MAX_CONTROLS:
        raise ValueError("Invalid named controls.")
    for name, value in controls.items():
        if not isinstance(name, str) or len(name) > 40 or type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("Invalid named control value.")
    package = rig.get("package")
    if package is not None:
        if not isinstance(package, dict) or set(package) - {"id", "effect", "name", "version", "group", "layer",
                                                            "edge", "definition"}:
            raise ValueError("Invalid effect package record.")
        if not isinstance(package.get("id"), str) or not _PACKAGE_ID.fullmatch(package["id"]):
            raise ValueError("Invalid effect package id.")
        if not isinstance(package.get("group"), str) or not _IDENTIFIER.fullmatch(package["group"]):
            raise ValueError("Invalid effect package group.")
        if type(package.get("layer")) is not int or not 0 <= package["layer"] < MAX_LAYERS:
            raise ValueError("Invalid effect package layer.")
        if package.get("edge", "in") not in EDGES:
            raise ValueError("Invalid transition edge.")
        if package.get("definition") is not None:
            validate_entry(package["definition"])
    expressions = rig.get("expressions", {})
    if not isinstance(expressions, dict) or set(expressions) - set(EFFECT_SPECS[kind]["animatable"]):
        raise ValueError("Only animatable values can follow an expression or a link.")
    names = {control_name(name) for name in controls}
    for record in expressions.values():
        if not isinstance(record, dict) or set(record) - {"expression", "link", "span"}:
            raise ValueError("Invalid expression record.")
        parse(record.get("expression"), names)
        if record.get("link") is not None:
            validate_link(record["link"])
        span = record.get("span", "clip")
        if span != "clip" and not (isinstance(span, list) and len(span) == 2
                                   and all(type(item) is int for item in span) and span[1] >= 0):
            raise ValueError("Invalid expression span.")


# ----- baking links and expressions
def _default_envelope(path) -> bytes:
    import waveforms
    return waveforms.compute_peaks(path)


def sound_envelope(editor, project, clip_id: str) -> bytes:
    """The sound level of a clip's media (waveforms peaks: 100 per second, 0..255). ``Editor.audio_envelope_reader``
    (a function of the media path) is used when set, else FFmpeg reads the file once (read-only)."""
    clip = project.clip(clip_id)
    source = project.source(clip.source_id)
    if not source.has_audio:
        raise ValueError("The clip to follow has no sound.")
    reader = getattr(editor, "audio_envelope_reader", None) or _default_envelope
    try:
        return bytes(reader(source.path))
    except (OSError, RuntimeError) as error:
        raise ValueError(f"The clip's sound could not be read: {error}") from None


def _sampler(project, clip, link: dict, envelopes: dict):
    """A function of the target effect's clock time -> the linked value (scale * source + offset)."""
    from fractions import Fraction
    period = float(1000 / Fraction(project.frame_rate))
    scale, offset = float(link.get("scale", 1.0)), float(link.get("offset", 0.0))
    delay = link.get("delay_frames", 0) * period
    source_clip = project.clip(link["clip_id"])

    def timeline(clock_ms):
        return clip.start_ms + clock_ms - clip.effect_offset_ms - delay

    if link["source"] == "effect":
        effect = next((item for item in source_clip.effects if item.id == link["effect_id"]), None)
        if effect is None:
            raise ValueError("The effect the link follows is no longer on its clip.")
        parameter = link["parameter"]
        if parameter not in EFFECT_SPECS[effect.kind]["ranges"]:
            raise ValueError("The link can only follow a number value.")

        def sample(clock_ms):
            local = timeline(clock_ms) - source_clip.start_ms + source_clip.effect_offset_ms
            return scale * float(effect_value(effect, parameter, local)) + offset
        return sample
    peaks = envelopes.get(link["clip_id"], b"")

    def level(clock_ms):
        media_ms = source_clip.in_ms + (timeline(clock_ms) - source_clip.start_ms) * source_clip.speed
        first = int(media_ms // 10)
        last = max(first + 1, int(math.ceil((media_ms + period * source_clip.speed) / 10)))
        window = peaks[max(0, first):max(0, last)]
        return scale * (max(window) / 255 if window else 0.0) + offset
    return level


def bake_record(project, clip, effect, parameter: str, record: dict, envelopes: dict) -> list[Keyframe]:
    """The keyframes of one stored expression / link on the frame grid."""
    if parameter not in EFFECT_SPECS[effect.kind]["animatable"]:
        raise ValueError("This value cannot be animated, so it cannot follow a link or an expression.")
    span = record.get("span", "clip")
    start, length = (clip.effect_offset_ms, clip.duration_ms) if span == "clip" else span
    low, high = EFFECT_SPECS[effect.kind]["ranges"][parameter]
    linked = _sampler(project, clip, record["link"], envelopes) if record.get("link") else None
    controls = (effect.rig or {}).get("controls", {})
    pairs = bake(record["expression"], start_ms=start, duration_ms=length, fps=project.frame_rate, low=low,
                 high=high, controls=controls, linked=linked)
    return [Keyframe(time, value, "linear") for time, value in pairs]


def _audio_links(project, records) -> set[str]:
    return {record["link"]["clip_id"] for record in records
            if record.get("link") and record["link"]["source"] == "audio"}


def _clip_records(clip) -> list[dict]:
    return [record for effect in clip.effects for record in ((effect.rig or {}).get("expressions") or {}).values()]


# ----- Editor commands
def _store(editor):
    store = getattr(editor, "effect_package_store", None)
    if store is None:
        raise ValueError("No effect package library is open. Open Cutroom's window first.")
    return store


def install_effect_package(self, path: str) -> str:
    """Install a .cutroomfx package into the package library (the owner's choice of file); returns its id."""
    return _store(self).install(path)["id"]


def _place(project, clip, entry: dict, edge: str) -> tuple[int, int]:
    offset, duration = clip.effect_offset_ms, clip.duration_ms
    if entry["type"] != "transition":
        return offset, duration
    length = min(entry["duration_ms"], duration)
    return (offset, length) if edge == "in" else (offset + duration - length, length)


def _group_effects(project, clip, package: dict, entry: dict, values: dict, edge: str, group: str) -> list[Effect]:
    start, length = _place(project, clip, entry, edge)
    effects = build_layers(entry, values, start_ms=start, length_ms=length, fps=project.frame_rate,
                           end_ms=clip.duration_ms + clip.effect_offset_ms)
    for index, effect in enumerate(effects):
        record = {"id": package["id"], "effect": entry["id"], "name": entry["name"], "version": package["version"],
                  "group": group, "layer": index, "edge": edge}
        if index == 0:
            record["definition"] = deepcopy(entry)
        effect.rig["package"] = record
    return effects


def apply_effect_package(self, clip_id: str, package_effect: str, controls: dict | None = None,
                         edge: str = "in") -> str:
    """Put an installed package effect ("<package id>/<effect id>") on a clip as ordinary effects, one undo step;
    returns the group id that ties its layers together."""
    package, entry = _store(self).entry(package_effect)
    if edge not in EDGES:
        raise ValueError("A transition goes at the clip's start ('in') or end ('out').")
    values = control_values(entry, controls)

    def apply(project) -> str:
        clip = project.clip(clip_id)
        self._unlocked(project, clip.track_id, clip)
        if clip.is_group or project.track(clip.track_id).kind != "Video":
            raise ValueError("Picture effects require a clip on a Video track.")
        group = uuid4().hex
        effects = _group_effects(project, clip, package, entry, values, edge, group)
        if len(clip.effects) + len(effects) > MAX_EFFECTS:
            raise ValueError(f"A clip can contain at most {MAX_EFFECTS} effects.")
        clip.effects.extend(effects)
        return group
    return self._change(apply)


def package_group(clip, group_id: str) -> list[Effect]:
    return [effect for effect in clip.effects
            if ((effect.rig or {}).get("package") or {}).get("group") == group_id]


def set_package_controls(self, clip_id: str, group_id: str, controls: dict) -> None:
    """Change an applied package's named controls: its layers are built again (values, keys, expressions) in place,
    keeping their ids, order and on / off state. One undo step."""
    if not isinstance(controls, dict) or not controls:
        raise ValueError("Give the controls to change, for example {\"Strength\": 70}.")

    def change(project) -> None:
        clip = project.clip(clip_id)
        self._unlocked(project, clip.track_id, clip)
        members = package_group(clip, group_id)
        head = next((effect for effect in members if effect.rig["package"].get("definition")), None)
        if head is None:
            raise ValueError("That package effect is no longer on this clip.")
        record = head.rig["package"]
        entry = validate_entry(record["definition"])
        values = control_values(entry, {**head.rig.get("controls", {}), **controls})
        package = {"id": record["id"], "version": record.get("version", "1.0")}
        fresh = _group_effects(project, clip, package, entry, values, record.get("edge", "in"), group_id)
        for effect in members:
            layer = effect.rig["package"]["layer"]
            if layer < len(fresh):
                effect.params, effect.keyframes = fresh[layer].params, fresh[layer].keyframes
                effect.rig = fresh[layer].rig
    self._change(change)


def link_parameter(self, clip_id: str, effect_id: str, parameter: str, source_clip_id: str, source: str = "effect",
                   source_effect_id: str = "", source_parameter: str = "", scale: float = 1.0, offset: float = 0.0,
                   delay_frames: int = 0, expression: str = "v") -> int:
    """Make an animatable value follow another effect's value or a clip's sound level (scale * value + offset,
    delay_frames later), baked into keyframes on the frame grid; the link is kept to bake again. Returns the key
    count."""
    link = {"source": source, "clip_id": source_clip_id, "scale": scale, "offset": offset,
            "delay_frames": delay_frames}
    if source == "effect":
        link.update(effect_id=source_effect_id, parameter=source_parameter)
    validate_link(link)
    if source == "effect" and (source_clip_id, source_effect_id, source_parameter) == (clip_id, effect_id, parameter):
        raise ValueError("A value cannot follow itself.")
    envelopes = {source_clip_id: sound_envelope(self, self.project, source_clip_id)} if source == "audio" else {}

    def change(project) -> int:
        clip, effect = self._effect(project, clip_id, effect_id)
        record = {"expression": expression or "v", "link": link, "span": "clip"}
        rig = deepcopy(effect.rig) if effect.rig else {}
        rig.setdefault("expressions", {})[parameter] = record
        effect.keyframes[parameter] = bake_record(project, clip, effect, parameter, record, envelopes)
        effect.rig = rig
        return len(effect.keyframes[parameter])
    return self._change(change)


def bake_expression(self, clip_id: str, effect_id: str, parameter: str, expression: str = "",
                    remove: bool = False) -> int:
    """Bake an expression (t, f, v, named controls) into keyframes of one value on the frame grid and keep it with
    the effect. An empty expression bakes the stored one again (Re-bake); ``remove`` forgets the expression and keeps
    the keys. Returns the key count."""
    clip_now = self.project.clip(clip_id)
    effect_now = next((item for item in clip_now.effects if item.id == effect_id), None)
    stored = ((effect_now.rig or {}).get("expressions") or {}).get(parameter) if effect_now else None
    if not expression and stored is None and not remove:
        raise ValueError("This value has no expression yet: write one.")
    if remove and stored is None:
        raise ValueError("This value has no expression to remove.")
    envelopes = {}
    if stored and not remove:
        for linked in _audio_links(self.project, [stored]):
            envelopes[linked] = sound_envelope(self, self.project, linked)

    def change(project) -> int:
        clip, effect = self._effect(project, clip_id, effect_id)
        rig = deepcopy(effect.rig) if effect.rig else {}
        records = rig.setdefault("expressions", {})
        if remove:
            records.pop(parameter, None)
            effect.rig = rig if (records or rig.get("package") or rig.get("controls")) else None
            return 0
        record = dict(records.get(parameter) or {"link": None, "span": "clip"})
        if expression:
            record["expression"] = expression
        records[parameter] = record
        effect.rig = rig
        effect.keyframes[parameter] = bake_record(project, clip, effect, parameter, record, envelopes)
        return len(effect.keyframes[parameter])
    return self._change(change)


def rebake_expressions(self, clip_id: str = "") -> int:
    """Bake every stored link and expression again (on one clip, or on every clip when clip_id is empty), after a
    linked value, the sound or the clip's length changed. One undo step; returns how many values were baked."""
    clips = [self.project.clip(clip_id)] if clip_id else list(self.project.clips)
    records = [record for clip in clips for record in _clip_records(clip)]
    if not records:
        raise ValueError("No value follows a link or an expression here.")
    envelopes = {linked: sound_envelope(self, self.project, linked) for linked in _audio_links(self.project, records)}

    def change(project) -> int:
        count = 0
        for clip in (project.clip(clip_id),) if clip_id else project.clips:
            for effect in clip.effects:
                for parameter, record in ((effect.rig or {}).get("expressions") or {}).items():
                    self._unlocked(project, clip.track_id, clip)
                    effect.keyframes[parameter] = bake_record(project, clip, effect, parameter, record, envelopes)
                    count += 1
        return count
    return self._change(change)


METHODS = {"install_effect_package": install_effect_package, "apply_effect_package": apply_effect_package,
           "set_package_controls": set_package_controls, "link_parameter": link_parameter,
           "bake_expression": bake_expression, "rebake_expressions": rebake_expressions}


def attach(editor_class) -> None:
    """Give the Editor the effect package / link / expression commands, ``effect_package_store`` (None until the
    window opens the library) and ``audio_envelope_reader`` (None: FFmpeg reads the sound)."""
    for name in ("effect_package_store", "audio_envelope_reader"):
        if name not in editor_class.__dict__:
            setattr(editor_class, name, None)
    for name, function in METHODS.items():
        if getattr(editor_class, name, None) is None:
            setattr(editor_class, name, function)


__all__ = ["CURVES", "EXTENSION", "FORMAT_VERSION", "METHODS", "PACKAGE_FORMAT", "PackageError", "PackageStore",
           "attach", "bake_record", "build_layers", "control_values", "load_json", "mapped_values",
           "package_from_effects", "package_group", "read_package", "sound_envelope", "validate_entry",
           "validate_link", "validate_package", "validate_rig", "write_package"]
