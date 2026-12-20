"""Recent projects (UI_GAP_LIST row 4): the last ten projects opened or saved, for File > Open Recent and the Home
page.

    <data folder>/recent_projects.json   {"format": FORMAT, "version": 1, "projects": [{path, name, when}, ...]}

Newest first, at most LIMIT, one entry per file (the same file opened again moves to the top). Only the path, the
project's name and when it was last opened or saved are kept - never the project itself. A missing or damaged file
reads as an empty list; writing is whole or not at all. Paths are compared the way the Media Bin compares them
(resolved, Windows case-folded), so "C:\\a.json" and "c:\\A.json" are one entry.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import tempfile
import time

FORMAT = "cutroom-local-recent-projects"
VERSION = 1
LIMIT = 10


@dataclass(frozen=True)
class RecentProject:
    path: Path
    name: str
    when: float   # time.time() of the last open or save

    @property
    def exists(self) -> bool:
        return self.path.is_file()


def _key(path) -> str:
    return os.path.normcase(str(Path(path).resolve(strict=False)))


class RecentProjects:
    def __init__(self, data_dir) -> None:
        self.file = Path(data_dir) / "recent_projects.json"

    def list(self) -> list[RecentProject]:
        """The recent projects, newest first (files that are gone are listed too: the menu greys them)."""
        try:
            data = json.loads(self.file.read_text(encoding="utf-8"))
            if data.get("format") != FORMAT or data.get("version") != VERSION:
                return []
            entries = [RecentProject(Path(item["path"]), str(item.get("name") or Path(item["path"]).stem),
                                     float(item.get("when") or 0)) for item in data.get("projects", [])
                       if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]]
        except (OSError, ValueError, TypeError, AttributeError):
            return []
        return entries[:LIMIT]

    def add(self, path, name: str = "", *, when: float | None = None) -> list[RecentProject]:
        """Put ``path`` at the top (once); keep LIMIT entries."""
        entry = RecentProject(Path(path).resolve(strict=False), str(name or Path(path).stem)[:120],
                              time.time() if when is None else float(when))
        others = [item for item in self.list() if _key(item.path) != _key(entry.path)]
        entries = [entry, *others][:LIMIT]
        self._write(entries)
        return entries

    def remove(self, path) -> None:
        self._write([item for item in self.list() if _key(item.path) != _key(path)])

    def clear(self) -> None:
        self._write([])

    def _write(self, entries) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        data = {"format": FORMAT, "version": VERSION,
                "projects": [{"path": str(item.path), "name": item.name, "when": item.when} for item in entries]}
        descriptor, name = tempfile.mkstemp(prefix=".recent.", suffix=".tmp", dir=self.file.parent)
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=1)
            os.replace(temporary, self.file)
        finally:
            temporary.unlink(missing_ok=True)


__all__ = ["LIMIT", "RecentProject", "RecentProjects"]
