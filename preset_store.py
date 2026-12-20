"""Local title/effect preset library: validated versioned JSON, reused across projects.

Presets are app-level data (not project data): they live under the app data
directory and never reference media paths, so every project may apply them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any
from uuid import uuid4

from effects import EFFECT_SPECS, effect_from_dict, graphic_from_dict
from easing import validate_curve

PRESET_FORMAT = "cutroom-local-presets"
SCHEMA_VERSION = 1
MAX_PRESET_BYTES = 5 * 1024 * 1024
MAX_PRESETS = 500
MAX_KEYFRAMES = 200
FINAL_CHARACTER = re.compile(r"\S[\S \t]*\S|\S")
PRESET_FILE = "presets.json"


@dataclass
class Preset:
    id: str
    name: str
    kind: str  # "title" or "effect"
    payload: dict[str, Any]
    tags: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        if self.kind == "title":
            return f"{self.name} (Title)"
        if self.kind == "easing":
            return f"{self.name} (Easing)"
        if self.kind in ("motion_title", "transition", "caption"):
            return f"{self.name} ({self.kind.replace('_', ' ').title()})"
        return f"{self.name} ({self.payload.get('kind', '?')} effect)"

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "kind": self.kind,
                "payload": deepcopy(self.payload), "tags": list(self.tags)}


class PresetStore:
    def __init__(self, directory: str | os.PathLike[str]) -> None:
        self.directory = Path(directory).resolve(strict=False)
        self.path = self.directory / PRESET_FILE

    # -- storage helpers ---------------------------------------------------

    def _read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"format": PRESET_FORMAT, "schema_version": SCHEMA_VERSION, "presets": []}
        if self.path.stat().st_size > MAX_PRESET_BYTES:
            raise ValueError("The preset library exceeds its 5 MB limit.")
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                data = json.load(stream)
        except (json.JSONDecodeError, UnicodeError, RecursionError) as error:
            raise ValueError("The preset library is damaged or is not valid UTF-8 JSON.") from error
        return self._checked_library(data)

    @staticmethod
    def _checked_library(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict) or data.get("format") != PRESET_FORMAT:
            raise ValueError("This is not a Cutroom Local preset library.")
        if data.get("schema_version") != SCHEMA_VERSION:
            raise ValueError("Unsupported preset library version.")
        if not isinstance(data.get("presets"), list):
            raise ValueError("Invalid preset list.")
        return data

    def _write(self, data: dict[str, Any]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if len(payload.encode("utf-8")) > MAX_PRESET_BYTES:
            raise ValueError("The preset library exceeds its 5 MB limit.")
        temporary: Path | None = None
        descriptor: int | None = None
        try:
            descriptor, name = tempfile.mkstemp(
                prefix=f".{self.path.name}.", suffix=".tmp", dir=self.directory
            )
            temporary = Path(name)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                descriptor = None
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if descriptor is not None:
                os.close(descriptor)
            if temporary is not None and temporary.exists():
                temporary.unlink()

    # -- validation --------------------------------------------------------

    def _validated(self, data: dict[str, Any]) -> Preset:
        if not isinstance(data, dict) or set(data) - {"id", "name", "kind", "payload", "tags"}:
            raise ValueError("Invalid preset record.")
        preset_id = data.get("id")
        name = data.get("name")
        kind = data.get("kind")
        payload = data.get("payload")
        tags = data.get("tags", [])
        if not isinstance(tags, list) or len(tags) > 20 or any(not isinstance(tag, str) or not tag.strip() or len(tag) > 40 or "\0" in tag for tag in tags):
            raise ValueError("Use up to twenty visible tags, each at most forty characters.")
        if not isinstance(preset_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{4,128}", preset_id):
            raise ValueError("Invalid preset ID.")
        if (
            not isinstance(name, str)
            or not FINAL_CHARACTER.fullmatch(name)
            or len(name) > 128
            or "\0" in name
        ):
            raise ValueError("Preset names must be 1-128 visible characters.")
        if kind not in ("title", "effect", "easing", "motion_title", "transition", "caption"):
            raise ValueError("A preset must be a title, effect or easing preset.")
        if not isinstance(payload, dict):
            raise ValueError("Invalid preset payload.")
        if kind == "title":
            if graphic_from_dict(payload).kind in ("null", "composition", "adjustment"):
                raise ValueError("Create null layers with the visual group controls.")
        elif kind == "easing":
            if set(payload) != {"curve"}:
                raise ValueError("An easing preset contains only its curve control coordinates.")
            validate_curve(payload["curve"])
        elif kind in ("motion_title", "transition", "caption"):
            from motion_templates import validate
            validate(kind, payload)
        else:
            self._validated_effect_payload(payload)
        return Preset(preset_id, name, kind, payload, tags)

    @staticmethod
    def _validated_effect_payload(payload: dict[str, Any]) -> None:
        effect_kind = payload.get("kind")
        if effect_kind not in EFFECT_SPECS:
            raise ValueError("Unknown effect preset kind.")
        params = payload.get("params", {})
        keyframes = payload.get("keyframes", {})
        if not isinstance(params, dict) or not isinstance(keyframes, dict):
            raise ValueError("Invalid effect preset parameters.")
        if set(params) - set(EFFECT_SPECS[effect_kind]["defaults"]):
            raise ValueError("An effect preset parameter is not supported by this build.")
        if set(keyframes) - set(EFFECT_SPECS[effect_kind]["defaults"]):
            raise ValueError("An effect preset animation is not supported by this build.")
        if sum(len(values) for values in keyframes.values()) > MAX_KEYFRAMES:
            raise ValueError("An effect preset has more keyframes than the supported limit.")
        try:
            effect_from_dict({"id": "validate-only", "kind": effect_kind,
                              "params": deepcopy(params), "keyframes": deepcopy(keyframes)})
        except ValueError as error:
            raise ValueError(f"Invalid effect preset: {error}") from error

    # -- operations --------------------------------------------------------

    def save_preset(self, kind: str, name: str, payload: dict[str, Any],
                    preset_id: str | None = None, *, tags=None) -> str:
        """Create or replace (same name, same kind) one validated preset."""
        data = self._read()
        previous = next((item for item in data["presets"] if item.get("kind") == kind and item.get("name") == name), {})
        preset = self._validated({
            "id": preset_id or previous.get("id") or uuid4().hex,
            "name": name, "kind": kind,
            "payload": deepcopy(payload),
            "tags": tags if tags is not None else previous.get("tags", []),
        })
        kept = [item for item in data["presets"]
                if not (item.get("kind") == kind and item.get("name") == name)]
        kept.append(preset.to_dict())
        if len(kept) > MAX_PRESETS:
            raise ValueError(f"The preset library is limited to {MAX_PRESETS} presets.")
        data["presets"] = kept
        self._write(data)
        return preset.id

    def list_presets(self, kind: str | None = None) -> list[Preset]:
        result = []
        for record in self._read()["presets"]:
            try:
                result.append(self._validated(record))
            except (ValueError, KeyError):
                continue  # Damaged entries are skipped: the library stays usable.
        if kind is not None:
            result = [item for item in result if item.kind == kind]
        return sorted(result, key=lambda preset: preset.name.casefold())

    def load_preset(self, preset_id: str) -> Preset:
        if not isinstance(preset_id, str):
            raise ValueError("Invalid preset selection.")
        for preset in self.list_presets():
            if preset.id == preset_id:
                return preset
        raise ValueError("The selected preset no longer exists.")

    def delete_preset(self, preset_id: str) -> bool:
        data = self._read()
        kept = [item for item in data["presets"] if item.get("id") != preset_id]
        if len(kept) == len(data["presets"]):
            raise ValueError("The preset no longer exists.")
        data["presets"] = kept
        self._write(data)
        return True
