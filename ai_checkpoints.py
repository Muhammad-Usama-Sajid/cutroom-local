"""Recovery checkpoints before AI edits (owner's decisions P18, Q5 and 37 of 12 November 2026: "a lightweight
recovery checkpoint before every AI edit group").

Auto Edit applies its plans directly to the open timeline. Before each one it saves the project as it is - the
project's data only, never media - so the owner can come back to that moment later: after other edits, after Undo's
history is gone, after a restart or a crash. Auto Edit > Restore AI Checkpoint... lists them; a restore is one undo
step (Editor.restore_checkpoint).

    <data folder>/checkpoints/<project id>/<number>-<random>.checkpoint.gz

One compressed file per checkpoint, two lines of JSON: a small header (when it was made, its label, the sequence that
was open) and the project record (Project.to_dict). The list reads only the headers. Files are written whole or not
at all (a temporary file, then a rename), the number grows by one per checkpoint - the order never depends on the
PC's clock - and each project keeps its newest KEEP.
"""

from __future__ import annotations

from dataclasses import dataclass
import gzip
import json
import os
from pathlib import Path
import re
import tempfile
import time
from uuid import uuid4
import zlib

from project import Project
from project_store import MAX_PROJECT_BYTES

FORMAT = "cutroom-local-ai-checkpoint"
VERSION = 1
KEEP = 20
_NAME = re.compile(r"([0-9]{8,12})-[a-f0-9]{8}\.checkpoint\.gz\Z")
_PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
_UNREADABLE = (OSError, EOFError, ValueError, zlib.error)  # A missing, cut-off or damaged file.


@dataclass(frozen=True)
class Checkpoint:
    path: Path
    project_id: str
    created: float   # Seconds since 1970 (time.time()) when it was saved.
    label: str       # What was about to happen, for example "Before Auto Edit: Clean a talk".
    sequence: str    # The sequence that was open.


class CheckpointStore:
    def __init__(self, data_dir: str | os.PathLike[str], keep: int = KEEP) -> None:
        if type(keep) is not int or keep < 1:
            raise ValueError("A project keeps at least one checkpoint.")
        self.directory = Path(data_dir).resolve(strict=False) / "checkpoints"
        self.keep = keep

    def _folder(self, project_id: str) -> Path:
        if not isinstance(project_id, str) or not _PROJECT_ID.match(project_id):
            raise ValueError("Invalid project ID for a checkpoint.")
        return self.directory / project_id

    def _files(self, project_id: str) -> list[tuple[int, Path]]:
        """(number, path) of the project's checkpoint files, the newest first."""
        folder = self._folder(project_id)
        if not folder.is_dir():
            return []
        found = []
        for path in folder.iterdir():
            match = _NAME.match(path.name)
            if match and not path.is_symlink():
                found.append((int(match.group(1)), path))
        return sorted(found, key=lambda item: (item[0], item[1].name), reverse=True)

    def save(self, project: Project, label: str) -> Checkpoint:
        """Save ``project`` as it is now and drop the project's checkpoints beyond the newest ``keep``. Raises
        OSError or ValueError when it cannot be written: the caller then makes no AI edit."""
        folder = self._folder(project.id)
        folder.mkdir(parents=True, exist_ok=True)
        existing = self._files(project.id)
        number = existing[0][0] + 1 if existing else 1
        header = {"format": FORMAT, "version": VERSION, "project_id": project.id, "created": time.time(),
                  "label": str(label)[:200], "sequence": project.sequence_name}
        record = json.dumps(project.to_dict(), ensure_ascii=False, allow_nan=False)
        if len(record.encode("utf-8")) > MAX_PROJECT_BYTES:
            raise ValueError("The project exceeds the 50 MB project-data limit.")
        target = folder / f"{number:08d}-{uuid4().hex[:8]}.checkpoint.gz"
        payload = (json.dumps(header, ensure_ascii=False) + "\n" + record + "\n").encode("utf-8")
        _write_whole(target, gzip.compress(payload, compresslevel=5))
        for _number, path in existing[self.keep - 1:]:
            path.unlink(missing_ok=True)
        return Checkpoint(target, project.id, header["created"], header["label"], header["sequence"])

    def list(self, project_id: str) -> list[Checkpoint]:
        """The project's checkpoints, the newest first. A file that cannot be read is left out (and kept on disk)."""
        result = []
        for _number, path in self._files(project_id):
            try:
                with gzip.open(path, "rt", encoding="utf-8") as stream:
                    header = json.loads(stream.readline(65536))
                _check_header(header, project_id)
                result.append(Checkpoint(path, project_id, float(header["created"]), str(header["label"]),
                                         str(header["sequence"])))
            except _UNREADABLE + (KeyError, TypeError):
                continue
        return result

    def load(self, checkpoint: Checkpoint) -> Project:
        """The project a checkpoint holds. Raises ValueError (a sentence for the owner) when the file is gone or
        damaged."""
        path = self._owned(checkpoint)
        try:
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                header = json.loads(stream.readline(65536))
                _check_header(header, checkpoint.project_id)
                text = stream.read(MAX_PROJECT_BYTES + 1)
            if len(text) > MAX_PROJECT_BYTES:
                raise ValueError("too large")
            project = Project.from_dict(json.loads(text))
        except _UNREADABLE + (KeyError, TypeError, RecursionError) as error:
            raise ValueError(f"This checkpoint cannot be read ({error}). The others are not affected.") from error
        if project.id != checkpoint.project_id:
            raise ValueError("This checkpoint cannot be read (it holds another project). The others are not affected.")
        return project

    def discard(self, checkpoint: Checkpoint) -> None:
        """Remove one checkpoint (the AI edit it was made for changed nothing)."""
        self._owned(checkpoint).unlink(missing_ok=True)

    def _owned(self, checkpoint: Checkpoint) -> Path:
        path = Path(checkpoint.path)
        if (not _NAME.match(path.name) or path.is_symlink()
                or path.resolve(strict=False).parent != self._folder(checkpoint.project_id)):
            raise ValueError("This file is not one of the project's checkpoints.")
        return path


def _check_header(header, project_id: str) -> None:
    if (not isinstance(header, dict) or header.get("format") != FORMAT or header.get("version") != VERSION
            or header.get("project_id") != project_id):
        raise ValueError("not a checkpoint of this project")


def _write_whole(target: Path, data: bytes) -> None:
    """Write ``data`` to ``target`` so that the file is there complete or not at all (project_store's way: a
    temporary file in the same folder, flushed to the disk, then renamed)."""
    descriptor, name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


__all__ = ["Checkpoint", "CheckpointStore", "FORMAT", "KEEP"]
