"""Versioned project files, atomic writes, and isolated recovery snapshots."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any
from uuid import uuid4

import file_moves
from project import Project, normalized_path


MAX_PROJECT_BYTES = 50 * 1024 * 1024
RECOVERY_FORMAT = "cutroom-local-recovery"
_SNAPSHOT_NAME = re.compile(r"([A-Za-z0-9_-]{1,128})-[0-9]+-[a-f0-9]{8}\.recovery\.json\Z")


def _read_json(path: Path) -> dict[str, Any]:
    if path.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("The project exceeds the 50 MB project-data limit.")
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (json.JSONDecodeError, UnicodeError, RecursionError) as error:
        raise ValueError("The project file is damaged or is not valid UTF-8 JSON.") from error
    if not isinstance(data, dict):
        raise ValueError("Invalid project file structure.")
    return data


def _atomic_write(data: dict[str, Any], target: Path, *, create_only: bool = False) -> None:
    # Serialize before creating anything so invalid data cannot touch a save.
    payload = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if len(payload.encode("utf-8")) > MAX_PROJECT_BYTES:
        raise ValueError("The project exceeds the 50 MB project-data limit.")
    temporary: Path | None = None
    descriptor: int | None = None
    try:
        descriptor, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        temporary = Path(name)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            descriptor = None
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if create_only:
            # Publish only after the complete file is flushed. Windows rename
            # refuses an existing destination; elsewhere link is atomic and
            # fails if another process created the destination in the meantime.
            if os.name == "nt":
                os.rename(temporary, target)
            else:
                os.link(temporary, target)
        else:
            file_moves.replace(temporary, target)  # A scanner's brief hold on the saved file is waited out.
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if temporary is not None and temporary.exists():
            temporary.unlink()


def save_project(project: Project, path: str | os.PathLike[str]) -> None:
    project.validate()
    target = Path(path).resolve(strict=False)
    key = normalized_path(target)
    if any(source.path and normalized_path(source.path) == key for source in project.sources):
        raise ValueError("A project save cannot overwrite a source media file. Choose a project filename.")
    _atomic_write(project.to_dict(), target)


def save_new_project(project: Project, path: str | os.PathLike[str]) -> None:
    """Atomically create a project without ever replacing an existing file."""
    project.validate()
    target = Path(path).absolute()
    key = normalized_path(target)
    if any(source.path and normalized_path(source.path) == key for source in project.sources):
        raise ValueError("A project save cannot overwrite a source media file. Choose a project filename.")
    _atomic_write(project.to_dict(), target, create_only=True)


def load_project(path: str | os.PathLike[str]) -> Project:
    target = Path(path).resolve(strict=True)
    data = _read_json(target)
    # Relative references are anchored to the saved project, never the launch CWD.
    _anchor_relative_paths(data, target.parent)
    return Project.from_dict(data)


def _anchor_relative_paths(data, folder: Path) -> None:
    """Resolve relative media/LUT paths against the project file's folder,
    including inside nested compositions (collected/archived projects)."""
    def anchor(value):
        reference = Path(value)
        if not reference.is_absolute():
            reference = folder / reference
        return str(reference.resolve(strict=False))
    sources = data.get("sources")
    if isinstance(sources, list):
        for source in sources:
            if not isinstance(source, dict):
                continue
            if isinstance(source.get("path"), str) and not (source.get("media_type") == "Graphic" and source["path"] == ""):
                source["path"] = anchor(source["path"])
            graphic = source.get("graphic")
            if isinstance(graphic, dict) and graphic.get("kind") == "composition" and isinstance(graphic.get("composition"), dict):
                _anchor_relative_paths(graphic["composition"], folder)
    clips = data.get("clips")
    if isinstance(clips, list):
        for clip in clips:
            for effect in (clip.get("effects") or []) if isinstance(clip, dict) else []:
                params = effect.get("params") if isinstance(effect, dict) else None
                if (isinstance(params, dict) and effect.get("kind") == "lut"
                        and isinstance(params.get("path"), str) and params["path"]):
                    params["path"] = anchor(params["path"])


@dataclass(frozen=True)
class RecoverySnapshot:
    path: Path
    modified_time: float
    project_path: str | None
    name: str
    project_id: str


class RecoveryStore:
    def __init__(self, directory: str | os.PathLike[str], keep: int = 10) -> None:
        self.directory = Path(directory).resolve(strict=False)
        if type(keep) is not int or keep < 1:
            raise ValueError("Recovery history must keep at least one snapshot.")
        self.keep = keep

    def _owned_path(self, path: str | os.PathLike[str], project_id: str | None = None) -> Path:
        candidate = Path(path)
        match = _SNAPSHOT_NAME.fullmatch(candidate.name)
        if (
            match is None
            or (project_id is not None and match.group(1) != project_id)
            or candidate.is_symlink()
            or candidate.resolve(strict=False).parent != self.directory
        ):
            raise ValueError("This file is not an owned recovery snapshot.")
        return candidate.resolve(strict=False)

    def snapshot(self, project: Project, project_path: str | None) -> Path:
        project.validate()
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.directory / f"{project.id}-{time.time_ns()}-{uuid4().hex[:8]}.recovery.json"
        _atomic_write(
            {
                "format": RECOVERY_FORMAT,
                "schema_version": 1,
                "project_path": str(Path(project_path).resolve(strict=False)) if project_path else None,
                "project": project.to_dict(),
            },
            target,
        )
        previous = [item for item in self.candidates() if item.project_id == project.id]
        for item in previous[self.keep:]:
            self._owned_path(item.path, project.id).unlink(missing_ok=True)
        return target

    def load_snapshot(self, path: str | os.PathLike[str]) -> tuple[Project, str | None]:
        target = self._owned_path(path)
        data = _read_json(target)
        if data.get("format") != RECOVERY_FORMAT or type(data.get("schema_version")) is not int or data["schema_version"] != 1:
            raise ValueError("Unsupported recovery snapshot format.")
        project_path = data.get("project_path")
        if project_path is not None and (not isinstance(project_path, str) or not project_path or "\0" in project_path):
            raise ValueError("Invalid recovery project path.")
        project = Project.from_dict(data.get("project"))
        self._owned_path(target, project.id)
        return project, project_path

    def candidates(self) -> list[RecoverySnapshot]:
        if not self.directory.is_dir():
            return []
        result = []
        for path in self.directory.glob("*.recovery.json"):
            try:
                project, project_path = self.load_snapshot(path)
                result.append(RecoverySnapshot(path, path.stat().st_mtime, project_path, project.name, project.id))
            except (OSError, ValueError, TypeError):
                # Keep corrupt files for diagnostics; they cannot be offered as recovery.
                continue
        return sorted(result, key=lambda item: (item.modified_time, item.path.name), reverse=True)

    def discard(self, project_id: str) -> None:
        if not isinstance(project_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", project_id):
            raise ValueError("Invalid project ID for recovery cleanup.")
        if not self.directory.is_dir():
            return
        for path in self.directory.glob(f"{project_id}-*.recovery.json"):
            try:
                owned = self._owned_path(path, project_id)
            except ValueError:
                continue
            owned.unlink(missing_ok=True)
