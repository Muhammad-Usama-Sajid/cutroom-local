"""Safe JSON stores: the owner's rules and memories must never be wiped silently (architecture audit, report 11
finding P-M1, 17 Nov 2026).

Before, a damaged rules.json / memory.json was read as an empty store, and the next save wrote that empty store over
it - the owner's rules, their history and his memories were gone without a word (this laptop has powered off under
load many times, which can leave a half-written file).

    write_store(path, data)          atomic write (a .tmp file, then os.replace); the file it replaces is kept first as
                                     <name>.bak1 (older ones roll to .bak2, .bak3)
    read_store(path, valid, empty)   the store; a missing file -> empty(); a DAMAGED file (bad JSON, or JSON that
                                     valid() refuses) is moved aside to <name>.damaged-<time>.json (never overwritten),
                                     the newest good backup is copied back and returned, and a WARNING is logged; with
                                     no good backup the result is empty() and the damaged copy stays aside
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from pathlib import Path
from typing import Callable

BACKUPS = 3  # Rolling copies kept beside the store: .bak1 (newest) .. .bak3.

_LOG = logging.getLogger("cutroom")


def backup_path(path: Path, index: int) -> Path:
    return path.with_name(f"{path.name}.bak{index}")


def _load(path: Path, valid: Callable[[object], bool]):
    """The parsed store, or None when the file cannot be read, is not JSON or valid() refuses it."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if valid(data) else None


def read_store(path, valid: Callable[[object], bool], empty: Callable[[], dict]) -> dict:
    """The store at ``path`` (see the module text). Never writes over a damaged file."""
    path = Path(path)
    if not path.exists():
        return empty()
    data = _load(path, valid)
    if data is not None:
        return data
    stamp = time.strftime('%Y%m%d-%H%M%S')
    aside = path.with_name(f"{path.stem}.damaged-{stamp}{path.suffix}")
    number = 2
    while aside.exists():  # Damaged twice in one second: the first copy is kept too.
        aside, number = path.with_name(f"{path.stem}.damaged-{stamp}-{number}{path.suffix}"), number + 1
    try:
        os.replace(path, aside)
    except OSError:
        _LOG.warning("%s cannot be read and cannot be moved aside; it is left as it is", path)
        return empty()
    for index in range(1, BACKUPS + 1):
        backup = backup_path(path, index)
        restored = _load(backup, valid) if backup.exists() else None
        if restored is not None:
            shutil.copyfile(backup, path)
            _LOG.warning("%s was damaged: it is kept as %s and the last good copy (%s) was restored",
                         path, aside.name, backup.name)
            return restored
    _LOG.warning("%s was damaged and no good backup exists: it is kept as %s, and Cutroom starts with an empty "
                 "store", path, aside.name)
    return empty()


def write_store(path, data: dict, backups: int = BACKUPS) -> None:
    """Write ``data`` atomically; the file it replaces becomes .bak1 (older backups roll, the oldest drops)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    if path.exists() and backups > 0:
        for index in range(backups, 1, -1):
            older, newer = backup_path(path, index), backup_path(path, index - 1)
            if newer.exists():
                os.replace(newer, older)
        shutil.copyfile(path, backup_path(path, 1))
    os.replace(temporary, path)
