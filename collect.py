"""Collect Project: copy a project and every file it uses into one folder.

Creates <parent>/<name>/ with <name>.cutroom.json, Media/ (every used source
file, including inside nested compositions) and LUTs/ (every .cube used by an
effect). The saved project points at the copies, so the folder can move to
another PC. Original media and project are only READ. Work happens in a
hidden temporary folder that is renamed into place only when everything
succeeded; cancellation or failure removes that temporary folder only.
An existing destination folder is never overwritten.
"""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import shutil
import uuid

import media_engine as engine
from project_store import save_new_project

CHUNK = 4 * 1024 * 1024


def _unique(folder: Path, name: str, taken: set[str]) -> Path:
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, index = name, 2
    while candidate.casefold() in taken:
        candidate = f"{stem} ({index}){suffix}"
        index += 1
    taken.add(candidate.casefold())
    return folder / candidate


def _walk_sources(project_dict):
    """Yield every source dict, recursing into embedded compositions."""
    for source in project_dict.get("sources", []):
        yield source
        graphic = source.get("graphic") or {}
        if graphic.get("kind") == "composition" and isinstance(graphic.get("composition"), dict):
            yield from _walk_sources(graphic["composition"])


def _walk_luts(project_dict):
    for clip in project_dict.get("clips", []):
        for effect in clip.get("effects", []):
            if effect.get("kind") == "lut" and effect.get("params", {}).get("path"):
                yield effect["params"]
    for source in project_dict.get("sources", []):
        graphic = source.get("graphic") or {}
        if graphic.get("kind") == "composition" and isinstance(graphic.get("composition"), dict):
            yield from _walk_luts(graphic["composition"])


def _copy(source: Path, target: Path, cancel_event, advance) -> None:
    with source.open("rb") as reader, target.open("xb") as writer:
        while True:
            engine._check_cancel(cancel_event)
            chunk = reader.read(CHUNK)
            if not chunk:
                break
            writer.write(chunk)
            advance(len(chunk))
        writer.flush()
        os.fsync(writer.fileno())
    if target.stat().st_size != source.stat().st_size:
        raise engine.MediaError(f"Copy of {source.name} is incomplete.")


def collect_project(project, parent: Path, name: str, *, cancel_event=None, progress=None) -> Path:
    """Blocking worker operation. Returns the collected project file path."""
    if not isinstance(name, str) or not name.strip() or any(c in name for c in '<>:"/\\|?*') or len(name) > 120:
        raise ValueError("Choose a folder name without < > : \" / \\ | ? *.")
    parent = Path(parent).resolve()
    if not parent.is_dir():
        raise ValueError("Choose an existing folder to collect into.")
    final = parent / name.strip()
    if final.exists():
        raise ValueError(f"'{final.name}' already exists there. Choose another name; nothing is overwritten.")
    data = deepcopy(project.to_dict())
    sources = [s for s in _walk_sources(data) if s.get("media_type") != "Graphic" and s.get("path")]
    luts = list(_walk_luts(data))
    originals = {}
    for record in sources:
        path = Path(record["path"])
        if not path.is_file():
            raise engine.MediaError(f"Media is missing: {path}. Relink it before collecting.")
        originals.setdefault(os.path.normcase(str(path.resolve())), path.resolve())
    for params in luts:
        path = Path(params["path"])
        if not path.is_file():
            raise engine.MediaError(f"LUT file is missing: {path}.")
        originals.setdefault(os.path.normcase(str(path.resolve())), path.resolve())
    total = sum(path.stat().st_size for path in originals.values()) or 1
    done = 0

    def advance(count):
        nonlocal done
        done += count
        if progress:
            progress(min(99, done * 100 // total))

    staging = parent / f".collecting-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        media, lut_folder = staging / "Media", staging / "LUTs"
        media.mkdir()
        lut_folder.mkdir()
        taken_media, taken_luts, mapping = set(), set(), {}
        lut_keys = {os.path.normcase(str(Path(p["path"]).resolve())) for p in luts}
        for key, path in originals.items():
            folder, taken = (lut_folder, taken_luts) if key in lut_keys else (media, taken_media)
            target = _unique(folder, path.name, taken)
            _copy(path, target, cancel_event, advance)
            # Relative to the project file, so the collected folder can be moved
            # or archived and opened on another PC (load_project re-anchors).
            mapping[key] = f"{folder.name}/{target.name}"
        for record in sources:
            record["path"] = str(mapping[os.path.normcase(str(Path(record["path"]).resolve()))])
        for params in luts:
            params["path"] = str(mapping[os.path.normcase(str(Path(params["path"]).resolve()))])
        engine._check_cancel(cancel_event)
        from project import Project
        collected = Project.from_dict(data)
        save_new_project(collected, staging / f"{name.strip()}.cutroom.json")
        engine._check_cancel(cancel_event)
        os.rename(staging, final)  # Fails (keeps everything) if the name appeared meanwhile.
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    if progress:
        progress(100)
    return final / f"{name.strip()}.cutroom.json"


def archive_project(project, zip_path, *, cancel_event=None, progress=None) -> Path:
    """Collect into a temporary folder, then store it in a new .zip (never overwrites)."""
    import tempfile
    import zipfile
    zip_path = Path(zip_path)
    if zip_path.suffix.lower() != ".zip":
        raise ValueError("Choose a .zip file name.")
    if zip_path.exists():
        raise ValueError("That archive already exists; nothing is overwritten.")
    with tempfile.TemporaryDirectory(prefix="cutroom-archive-", dir=zip_path.parent) as scratch:
        name = zip_path.stem
        collect_project(project, Path(scratch), name, cancel_event=cancel_event,
                        progress=(lambda value: progress(min(90, value * 9 // 10))) if progress else None)
        folder = Path(scratch) / name
        partial = zip_path.with_name(f".{zip_path.name}.partial")
        try:
            with zipfile.ZipFile(partial, "x", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
                for path in sorted(folder.rglob("*")):
                    engine._check_cancel(cancel_event)
                    if path.is_file():
                        archive.write(path, f"{name}/{path.relative_to(folder).as_posix()}")
            os.rename(partial, zip_path)
        except BaseException:
            Path(partial).unlink(missing_ok=True)
            raise
    if progress:
        progress(100)
    return zip_path


def restore_archive(zip_path, parent, *, cancel_event=None) -> Path:
    """Safely extract an archive made by archive_project into a NEW folder."""
    import zipfile
    from pathlib import PurePosixPath
    parent = Path(parent).resolve()
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        tops = {PurePosixPath(n).parts[0] for n in names if n.strip("/")}
        if len(tops) != 1:
            raise ValueError("Not a Cutroom project archive (expected one top folder).")
        top = tops.pop()
        for info in archive.infolist():
            name = PurePosixPath(info.filename)
            if name.is_absolute() or ".." in name.parts or ":" in info.filename or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError("The archive contains an unsafe path or link.")
        final = parent / top
        if final.exists():
            raise ValueError(f"'{top}' already exists there; nothing is overwritten.")
        projects = [n for n in names if n.endswith(".cutroom.json") and PurePosixPath(n).parent == PurePosixPath(top)]
        if len(projects) != 1:
            raise ValueError("The archive does not contain exactly one project file.")
        staging = parent / f".restoring-{uuid.uuid4().hex}"
        staging.mkdir()
        try:
            for info in archive.infolist():
                engine._check_cancel(cancel_event)
                archive.extract(info, staging)
            os.rename(staging / top, final)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return final / PurePosixPath(projects[0]).name
