"""Style packages: one .cutroomstyle file to share a style (the owner's decisions P11 and Q19 of 12 November 2026).

A package is a zip with:

  manifest.json     format, version, the style's name, when it was made, the fonts (each: included or not, why, and
                    an alternative)
  style.json        every version of the style (its measurements and Style DNA), the active one, the owner's notes
  references.json   what was MEASURED in each reference video and picture - never the videos or pictures themselves
  presets.json      the caption looks the style's Style DNA names (so the look travels with the style)
  fonts/<file>      a font file ONLY when its licence allows sharing it (font_licences.family_status); otherwise the
                    manifest names the font and an alternative

Import never changes a saved style (P10): a name already in use is refused and the owner picks another. It warns
about every font that is neither in the package nor on this PC and offers the alternative (replace_fonts changes
the font in the imported caption looks); a font file the package carries goes into Cutroom's own fonts folder. A
caption look whose name is taken keeps the existing one. Everything is checked as data: only the members above,
no folder paths inside, size limits.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import zipfile

import font_licences

EXTENSION = ".cutroomstyle"
FORMAT = "cutroom-local-style-package"
VERSION = 1
MAX_JSON_BYTES = 20 * 1024 * 1024
MAX_FONT_BYTES = font_licences.MAX_FONT_BYTES
MAX_TOTAL_BYTES = 256 * 1024 * 1024
JSON_MEMBERS = ("manifest.json", "style.json", "references.json", "presets.json")
_SAFE_FILE = re.compile(r"[A-Za-z0-9 _().,+-]{1,120}\.(ttf|otf|ttc|otc)", re.IGNORECASE)
_SAFE_REFERENCE = re.compile(r"[^<>:\"/\\|?*\x00-\x1f]{1,160}\.(style|look)\.json")


def caption_looks(store, name, presets) -> list:
    """The caption presets (preset_store.Preset) named by any version's Style DNA."""
    wanted = set()
    for version in store.versions(name):
        dna = version.get("profile", {}).get("style_dna")
        if isinstance(dna, dict) and isinstance(dna.get("caption_preset"), str) and dna["caption_preset"].strip():
            wanted.add(dna["caption_preset"].strip().casefold())
    if not wanted or presets is None:
        return []
    return [preset for preset in presets.list_presets("caption") if preset.name.casefold() in wanted]


def style_fonts(store, name, presets) -> dict[str, list[str]]:
    """{font family: [the caption looks that use it]} for a style."""
    fonts: dict[str, list[str]] = {}
    for preset in caption_looks(store, name, presets):
        for family in font_licences.families_in(preset.payload):
            fonts.setdefault(family, []).append(preset.name)
    return fonts


def export_style(store, name, path, *, presets=None, font_index=None) -> dict:
    """Write the style ``name`` as one package at ``path`` (written whole, then moved into place). Returns
    {"path", "versions", "references", "fonts": [manifest rows]}."""
    if name not in store.names():
        raise ValueError("Unknown style profile.")
    path = Path(path)
    if path.suffix.lower() != EXTENSION:
        path = path.with_name(path.name + EXTENSION)
    index = font_licences.installed_fonts() if font_index is None else font_index
    looks = caption_looks(store, name, presets)
    fonts, files = [], {}
    for family, used_by in sorted(style_fonts(store, name, presets).items()):
        row = font_licences.family_status(family, index)
        entry = {"family": family, "used_by": used_by, "included": False, "files": [], "why": row["words"],
                 "alternative": row["alternative"]}
        if row["shareable"]:
            for font_file in row["files"]:
                member = Path(font_file).name
                if _SAFE_FILE.fullmatch(member) and Path(font_file).stat().st_size <= MAX_FONT_BYTES:
                    files[f"fonts/{member}"] = Path(font_file)
                    entry["files"].append(member)
            entry["included"] = bool(entry["files"])
        fonts.append(entry)
    references = store.references(name)
    manifest = {"format": FORMAT, "version": VERSION, "name": name,
                "exported": datetime.now().isoformat(timespec="seconds"), "fonts": fonts,
                "note": "Measurements only: the reference videos and pictures are not in this package."}
    from version import APP_VERSION
    manifest["cutroom"] = APP_VERSION
    style = {"name": name, "active": store.active(name)["number"], "versions": store.versions(name),
             "notes": store.notes(name)}
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".style-package.", suffix=".tmp", dir=path.parent)
    os.close(descriptor)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
            archive.writestr("style.json", json.dumps(style, indent=2, ensure_ascii=False))
            archive.writestr("references.json", json.dumps(references, indent=2, ensure_ascii=False))
            archive.writestr("presets.json", json.dumps([{"name": p.name, "kind": p.kind, "payload": p.payload,
                                                          "tags": list(p.tags)} for p in looks],
                                                        indent=2, ensure_ascii=False))
            for member, source in files.items():
                archive.write(source, member)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return {"path": path, "versions": len(style["versions"]),
            "references": len(references["videos"]) + len(references["pictures"]), "fonts": fonts}


def read_package(path) -> dict:
    """The package's parts, checked: {"manifest", "style", "references", "presets", "fonts": {member: bytes}}."""
    try:
        archive = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as error:
        raise ValueError(f"This is not a Cutroom style package: {error}") from error
    with archive:
        infos = archive.infolist()
        if sum(info.file_size for info in infos) > MAX_TOTAL_BYTES:
            raise ValueError("The package is too large.")
        parts, fonts = {}, {}
        for info in infos:
            name = info.filename
            pure = PurePosixPath(name)
            if info.is_dir():
                continue
            if name in JSON_MEMBERS:
                if info.file_size > MAX_JSON_BYTES:
                    raise ValueError(f"The package's {name} is too large.")
                try:
                    parts[name] = json.loads(archive.read(info).decode("utf-8"))
                except ValueError as error:
                    raise ValueError(f"The package's {name} is damaged: {error}") from error
            elif len(pure.parts) == 2 and pure.parts[0] == "fonts" and _SAFE_FILE.fullmatch(pure.parts[1]):
                if info.file_size > MAX_FONT_BYTES:
                    raise ValueError(f"The package's font {pure.parts[1]} is too large.")
                fonts[pure.parts[1]] = archive.read(info)
            else:
                raise ValueError(f"The package holds a file Cutroom does not expect: {name}")
    manifest = parts.get("manifest.json")
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise ValueError("This is not a Cutroom style package (its manifest is missing).")
    if not isinstance(manifest.get("version"), int) or manifest["version"] > VERSION:
        raise ValueError("This style package was made by a newer Cutroom. Update Cutroom to import it.")
    style = parts.get("style.json")
    if not isinstance(style, dict) or not isinstance(style.get("versions"), list):
        raise ValueError("The package has no style in it.")
    references = parts.get("references.json") if isinstance(parts.get("references.json"), dict) else {}
    presets = parts.get("presets.json") if isinstance(parts.get("presets.json"), list) else []
    rows = manifest.get("fonts") if isinstance(manifest.get("fonts"), list) else []
    manifest["fonts"] = [row for row in rows if isinstance(row, dict) and isinstance(row.get("family"), str)]
    return {"manifest": manifest, "style": style, "references": references, "presets": presets, "fonts": fonts}


def font_check(package: dict, installed) -> list[dict]:
    """Each font the style uses: {"family", "included", "installed", "missing", "alternative",
    "alternative_installed", "why"}. ``installed``: the family names on this PC (any case)."""
    have = {family.casefold() for family in installed}
    rows = []
    for row in package["manifest"]["fonts"]:
        family = row["family"]
        alternative = str(row.get("alternative") or font_licences.alternative(family))
        included = bool(row.get("included")) and any(name in package["fonts"] for name in row.get("files", []))
        on_pc = family.casefold() in have
        rows.append({"family": family, "included": included, "installed": on_pc,
                     "missing": not included and not on_pc, "alternative": alternative,
                     "alternative_installed": alternative.casefold() in have, "why": str(row.get("why", ""))[:300],
                     "used_by": [str(name) for name in row.get("used_by", [])][:20]})
    return rows


def _replace_fonts(value, replace: dict[str, str]):
    if isinstance(value, dict):
        return {key: (replace.get(item.casefold(), item) if key == "font_family" and isinstance(item, str)
                      else _replace_fonts(item, replace)) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_fonts(item, replace) for item in value]
    return value


def import_style(store, path, *, name=None, fonts_folder=None, presets=None, replace_fonts=None) -> dict:
    """Add the package's style as a NEW style (``name``, else the package's; a name in use is refused). Fonts the
    package carries go to ``fonts_folder``; ``replace_fonts`` ({family: alternative}) changes fonts in the caption
    looks it adds. Returns {"name", "fonts_added", "presets_added", "presets_kept", "fonts_replaced"}."""
    package = read_package(path)
    style = package["style"]
    name = (name or str(package["manifest"].get("name") or style.get("name") or "")).strip()
    store.add_imported(name, style["versions"], style.get("active"), style.get("notes") or "")
    result = {"name": name, "fonts_added": [], "presets_added": [], "presets_kept": [],
              "fonts_replaced": dict(replace_fonts or {})}
    references = package["references"]
    folder = store.library_folder(name)
    for kind in ("videos", "pictures"):
        entries = references.get(kind) if isinstance(references.get(kind), dict) else {}
        for file_name, measured in entries.items():
            if isinstance(file_name, str) and _SAFE_REFERENCE.fullmatch(file_name) and isinstance(measured, dict):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / file_name).write_text(json.dumps(measured, indent=2, ensure_ascii=False), encoding="utf-8")
    if fonts_folder is not None and package["fonts"]:
        fonts_folder = Path(fonts_folder)
        fonts_folder.mkdir(parents=True, exist_ok=True)
        for member, data in package["fonts"].items():
            target = fonts_folder / member
            if not target.exists() or target.read_bytes() != data:
                if target.exists():
                    target = fonts_folder / f"{Path(member).stem} ({name}){Path(member).suffix}"
                target.write_bytes(data)
            result["fonts_added"].append(target)
    if presets is not None:
        replace = {family.casefold(): alternative for family, alternative in (replace_fonts or {}).items()}
        taken = {preset.name.casefold() for preset in presets.list_presets("caption")}
        for entry in package["presets"]:
            if not isinstance(entry, dict) or entry.get("kind") != "caption" or not isinstance(entry.get("name"), str):
                continue
            if entry["name"].casefold() in taken:
                result["presets_kept"].append(entry["name"])
                continue
            tags = [tag for tag in entry.get("tags", []) if isinstance(tag, str)][:20]
            try:
                presets.save_preset("caption", entry["name"], _replace_fonts(entry.get("payload"), replace), tags=tags)
            except (TypeError, ValueError):
                continue
            result["presets_added"].append(entry["name"])
    return result


__all__ = ["EXTENSION", "FORMAT", "VERSION", "caption_looks", "export_style", "font_check", "import_style",
           "read_package", "style_fonts"]
