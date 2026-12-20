"""Brand Kit (owner's Build Addendum r3 section 6): a channel's visual identity, stored once and applied everywhere.

A kit is a folder <data>/brand_kits/<id>/ with kit.json and its own copies of the files it uses (media/, fonts/), so
it renders the same on any PC and travels as one .zip. kit.json:

    colors     named roles: primary, accent, background, text, caption_highlight ("#rrggbb")
    fonts      heading / body / caption: {"family", "file" (inside the kit, may be ""), "licence"}
    logos      primary / light / dark / icon: a media record or null
    intro      {"16:9": media record or null, "9:16": ...}; outro the same
    watermark  {"logo": logo role, "on_shorts": whether 9:16 sequences get it, and for each aspect "16:9" / "9:16":
                {"position": corner, "size": share of the width, "opacity", "margin": share of the width}}
    styles     caption / lower_third / title / thumbnail: {"font": font role, "color": colour role, "background":
               colour role or "" (keep), caption "highlight", thumbnail "accent"}. Applying a kit restyles the
               project's captions, lower thirds and titles; Template Studio binds templates to the roles (step 11)
    version    raised by every save; a project records the id, name and version it applied (Project.brand_kit),
               and a newer kit is OFFERED to the project, never applied silently

A media record keeps what the commands need without opening the file: file (relative to the kit), name, media_type,
duration_ms, width, height, fps, has_video, has_audio. resolved() turns the files into absolute paths; the editing
commands (Editor.apply_brand_kit / insert_brand_intro / insert_brand_outro / add_brand_watermark) take that plain
dict, so plans, recipes, Auto Edit and the Self-Test can use them like any other command.
"""

from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import time
import uuid
import zipfile

FORMAT = "cutroom-brand-kit"
COLOR_ROLES = ("primary", "accent", "background", "text", "caption_highlight")
FONT_ROLES = ("heading", "body", "caption")
LOGO_ROLES = ("primary", "light", "dark", "icon")
ASPECTS = ("16:9", "9:16")
CORNERS = ("top_left", "top_right", "bottom_left", "bottom_right")
STYLE_ROLES = ("caption", "lower_third", "title", "thumbnail")
WATERMARK_DEFAULTS = {"16:9": {"position": "bottom_right", "size": 0.12, "opacity": 0.85, "margin": 0.03},
                      "9:16": {"position": "top_right", "size": 0.22, "opacity": 0.85, "margin": 0.05}}
STYLE_DEFAULTS = {
    "caption": {"font": "caption", "color": "text", "highlight": "caption_highlight", "background": ""},
    "lower_third": {"font": "body", "color": "text", "background": "primary"},
    "title": {"font": "heading", "color": "text", "background": ""},
    "thumbnail": {"font": "heading", "color": "text", "accent": "accent", "background": "background"},
}
FONT_SUFFIXES = (".ttf", ".otf", ".ttc")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class BrandKitError(ValueError):
    """A kit could not be read, saved or used; safe to show."""


class HeldMedia(BrandKitError):
    """The content check is unsure about a file added to a kit: the owner may confirm it (ContentPolicy.confirm on
    ``path``) and then place ``record`` in the slot with BrandKitStore.place."""

    def __init__(self, message: str, path: str, group: str, key: str, record: dict):
        super().__init__(message)
        self.path, self.group, self.key, self.record = path, group, key, record


def new_kit(name: str) -> dict:
    name = (name or "").strip()
    if not name:
        raise BrandKitError("Give the kit a name (for example the channel's name).")
    return {
        "format": FORMAT, "version": 1, "id": uuid.uuid4().hex[:12], "name": name[:80],
        "colors": {"primary": "#1f6feb", "accent": "#ffd400", "background": "#101418", "text": "#ffffff",
                   "caption_highlight": "#ffd400"},
        "fonts": {role: {"family": "Segoe UI", "file": "", "licence": "Windows system font"} for role in FONT_ROLES},
        "logos": {role: None for role in LOGO_ROLES},
        "intro": {aspect: None for aspect in ASPECTS}, "outro": {aspect: None for aspect in ASPECTS},
        "watermark": {"logo": "primary", "on_shorts": True, **deepcopy(WATERMARK_DEFAULTS)},
        "styles": deepcopy(STYLE_DEFAULTS),
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def validate(kit: dict) -> dict:
    """Check a kit's structure; returns it. Raises BrandKitError with a readable reason."""
    if not isinstance(kit, dict) or kit.get("format") != FORMAT:
        raise BrandKitError("This is not a Cutroom Brand Kit.")
    if not isinstance(kit.get("id"), str) or not kit["id"] or not isinstance(kit.get("name"), str):
        raise BrandKitError("A Brand Kit needs an id and a name.")
    if type(kit.get("version")) is not int or kit["version"] < 1:
        raise BrandKitError("A Brand Kit needs a version number.")
    for role in COLOR_ROLES:
        if not _HEX.match(str(kit.get("colors", {}).get(role, ""))):
            raise BrandKitError(f"The colour '{role}' must look like #12abef.")
    for role in FONT_ROLES:
        font = kit.get("fonts", {}).get(role)
        if not isinstance(font, dict) or not str(font.get("family", "")).strip():
            raise BrandKitError(f"The {role} font needs a family name.")
    watermark = kit.get("watermark", {})
    if watermark.get("logo") not in LOGO_ROLES or type(watermark.get("on_shorts")) is not bool:
        raise BrandKitError("The watermark needs a logo role and whether it shows on Shorts.")
    for aspect in ASPECTS:
        place = watermark.get(aspect)
        if not isinstance(place, dict) or place.get("position") not in CORNERS:
            raise BrandKitError(f"The {aspect} watermark needs a corner.")
        for key, low, high in (("size", 0.02, 0.5), ("opacity", 0.05, 1.0), ("margin", 0.0, 0.2)):
            value = place.get(key)
            if type(value) not in (int, float) or not low <= value <= high:
                raise BrandKitError(f"The {aspect} watermark {key} must be between {low} and {high}.")
    styles = kit.get("styles")
    if not isinstance(styles, dict):
        raise BrandKitError("A Brand Kit needs its default styles.")
    for role in STYLE_ROLES:
        style = styles.get(role)
        if not isinstance(style, dict) or style.get("font") not in FONT_ROLES or style.get("color") not in COLOR_ROLES:
            raise BrandKitError(f"The {role.replace('_', ' ')} style needs a font role and a colour role.")
        for key in ("background", "highlight", "accent"):
            if style.get(key, "") not in ("", *COLOR_ROLES):
                raise BrandKitError(f"The {role.replace('_', ' ')} style's {key} must be a colour role.")
    for group in ("intro", "outro"):
        for aspect in ASPECTS:
            record = kit.get(group, {}).get(aspect)
            if record is not None:
                _check_record(record, f"{group} {aspect}")
    for role in LOGO_ROLES:
        record = kit.get("logos", {}).get(role)
        if record is not None:
            _check_record(record, f"{role} logo")
    return kit


def _check_record(record, label: str) -> None:
    if not isinstance(record, dict) or not record.get("file") or record.get("media_type") not in ("Video", "Image"):
        raise BrandKitError(f"The {label} is not a usable picture or video.")
    if type(record.get("duration_ms")) is not int or record["duration_ms"] <= 0:
        raise BrandKitError(f"The {label} has no length.")


def media_record(source, file_in_kit: str) -> dict:
    """What a command needs from a probed media Source, with its file named relative to the kit."""
    return {"file": file_in_kit.replace("\\", "/"), "name": source.name, "media_type": source.media_type,
            "duration_ms": int(source.duration_ms), "width": int(source.width or 0), "height": int(source.height or 0),
            "fps": float(source.fps or 0.0), "has_video": bool(source.has_video), "has_audio": bool(source.has_audio)}


def resolved(kit: dict, folder: Path) -> dict:
    """A copy of the kit whose media and font files are absolute paths (what the commands receive)."""
    kit = deepcopy(kit)
    folder = Path(folder)

    def fix(record):
        if record and record.get("file") and not Path(record["file"]).is_absolute():
            record["file"] = str(folder / record["file"])
    for role in LOGO_ROLES:
        fix(kit["logos"].get(role))
    for group in ("intro", "outro"):
        for aspect in ASPECTS:
            fix(kit[group].get(aspect))
    for font in kit["fonts"].values():
        if font.get("file") and not Path(font["file"]).is_absolute():
            font["file"] = str(folder / font["file"])
    return kit


def aspect_of(width: int, height: int) -> str:
    return "9:16" if height > width else "16:9"


def graphic_role(track_name: str, name: str) -> str:
    """Which kit style a text graphic takes: caption (on a "Captions..." track), lower_third (named so) or title."""
    if (track_name or "").casefold().startswith("caption"):
        return "caption"
    if re.search(r"lower[\s_-]*third", name or "", re.IGNORECASE):
        return "lower_third"
    return "title"


def composition_role(track_name: str, name: str) -> str:
    """Which kit style a starter or motion title (a composition) takes, from the starter's name or the clip's label:
    "Lower Third" the lower-third style, "Vertical Caption" (or one on a "Captions..." track) the caption style,
    any other title the title style - the same choice the Brand Kit window makes for a new starter."""
    if re.search(r"caption", name or "", re.IGNORECASE):
        return "caption"
    return graphic_role(track_name, name)


def style_graphic(kit: dict, graphic, role: str) -> None:
    """Give a text Graphic the kit's style for ``role``: font and text colour, plus the highlight and box colours
    when the graphic uses them (a kit never adds a box or a word highlight that was not there)."""
    style = kit["styles"][role]
    graphic.font_family = kit["fonts"][style["font"]]["family"]
    graphic.color = kit["colors"][style["color"]]
    if style.get("highlight") and graphic.highlight_color:
        graphic.highlight_color = kit["colors"][style["highlight"]]
    if style.get("background") and graphic.background:
        graphic.background = kit["colors"][style["background"]]


def style_composition(kit: dict, project_data: dict, role: str) -> dict:
    """A starter or motion title's inner project (plain data) in the kit's style for ``role``: its text in the
    role's font and colour, its card (a filled shape named "Card") in the role's background colour."""
    style = kit["styles"][role]
    data = deepcopy(project_data)
    for source in data.get("sources", []):
        graphic = source.get("graphic")
        if not isinstance(graphic, dict):
            continue
        if graphic.get("kind", "text") == "text":
            graphic["font_family"] = kit["fonts"][style["font"]]["family"]
            graphic["color"] = kit["colors"][style["color"]]
        elif source.get("name") == "Card" and style.get("background"):
            graphic["color"] = kit["colors"][style["background"]]
    return data


def watermark_box(kit: dict, width: int, height: int) -> tuple[dict, float, float, float, float, float]:
    """(logo record, x, y, box width, box height, opacity) of the kit's watermark on a width x height canvas.
    Raises BrandKitError when the kit has no logo or the watermark is off for this (vertical) shape."""
    mark = kit["watermark"]
    record = kit["logos"].get(mark["logo"]) or kit["logos"].get("primary")
    if record is None:
        raise BrandKitError(f"The Brand Kit '{kit['name']}' has no logo for the watermark.")
    aspect = aspect_of(width, height)
    if aspect == "9:16" and not mark["on_shorts"]:
        raise BrandKitError("This kit's watermark is turned off for vertical (Shorts) sequences.")
    place = mark[aspect]
    box_w = place["size"] * width
    ratio = (record["height"] / record["width"]) if record.get("width") and record.get("height") else 1.0
    box_h = box_w * ratio
    margin = place["margin"] * width
    x = margin if place["position"].endswith("left") else width - margin - box_w
    y = margin if place["position"].startswith("top") else height - margin - box_h
    return record, round(x, 1), round(y, 1), round(box_w, 1), round(box_h, 1), float(place["opacity"])


def font_files(kit: dict, folder: Path) -> list[Path]:
    """The kit's own font files that exist on this PC."""
    files = []
    for font in kit["fonts"].values():
        if font.get("file"):
            path = Path(font["file"]) if Path(font["file"]).is_absolute() else Path(folder) / font["file"]
            if path.is_file():
                files.append(path)
    return files


_REGISTERED: dict[str, tuple[int, list[str]]] = {}


def register_fonts(paths) -> list[str]:
    """Make font files usable by this process's text rendering (preview, export, Self-Test); returns the families.
    Each file is registered once, from its bytes, so no font file stays open (a kit can still be deleted or
    replaced). Needs the Qt application."""
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QFontDatabase
    families = []
    for path in paths:
        key = os.path.normcase(str(Path(path).resolve(strict=False)))
        if key not in _REGISTERED:
            try:
                ident = QFontDatabase.addApplicationFontFromData(QByteArray(Path(path).read_bytes()))
            except OSError:
                ident = -1
            _REGISTERED[key] = (ident, list(QFontDatabase.applicationFontFamilies(ident)) if ident >= 0 else [])
        families.extend(_REGISTERED[key][1])
    return families


def unregister_fonts() -> None:
    """Remove every font register_fonts added (tests: the process's fonts as they were)."""
    from PySide6.QtGui import QFontDatabase
    for ident, _families in _REGISTERED.values():
        if ident >= 0:
            QFontDatabase.removeApplicationFont(ident)
    _REGISTERED.clear()


class BrandKitStore:
    def __init__(self, folder: Path | str):
        self.folder = Path(folder)

    def kit_folder(self, kit_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{6,32}", kit_id or ""):
            raise BrandKitError("Unknown Brand Kit.")
        return self.folder / kit_id

    def kits(self) -> list[dict]:
        """The kits on this PC (a deleted kit's kit.json is renamed, so it is not listed)."""
        result = []
        if self.folder.is_dir():
            for path in sorted(self.folder.glob("*/kit.json")):
                try:
                    result.append(validate(json.loads(path.read_text(encoding="utf-8"))))
                except (OSError, ValueError):
                    continue
        return sorted(result, key=lambda kit: kit["name"].casefold())

    def get(self, kit_id: str, version: int | None = None) -> dict:
        """The kit as last saved, or one of its saved versions (kept in versions/, so a project that has not
        accepted a newer version keeps using the one it recorded)."""
        folder = self.kit_folder(kit_id)
        path = folder / "kit.json"
        if version is not None and (folder / "versions" / f"{int(version)}.json").is_file():
            path = folder / "versions" / f"{int(version)}.json"
        try:
            return validate(json.loads(path.read_text(encoding="utf-8")))
        except OSError as error:
            raise BrandKitError("This Brand Kit is no longer on this PC.") from error

    def resolved(self, kit_id: str, version: int | None = None) -> dict:
        return resolved(self.get(kit_id, version), self.kit_folder(kit_id))

    def save(self, kit: dict, *, bump: bool = True) -> dict:
        """Write the kit; every save after the first raises its version (projects are offered the update)."""
        validate(kit)
        folder = self.kit_folder(kit["id"])
        (folder / "versions").mkdir(parents=True, exist_ok=True)
        existing = folder / "kit.json"
        if bump and existing.exists():
            kit["version"] = int(json.loads(existing.read_text(encoding="utf-8")).get("version", 1)) + 1
        kit["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        text = json.dumps(kit, indent=1, ensure_ascii=False)
        for target in (folder / "versions" / f"{kit['version']}.json", existing):
            temporary = target.with_suffix(".tmp")
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, target)
        return kit

    def create(self, name: str) -> dict:
        return self.save(new_kit(name), bump=False)

    def add_file(self, kit: dict, source_path, subfolder: str = "media") -> str:
        """Copy a file into the kit (so the kit renders the same anywhere); returns its path inside the kit. The name
        starts with a short content hash, so a changed logo is a new file and never reuses an old cached picture."""
        import hashlib
        source_path = Path(source_path)
        with open(source_path, "rb") as stream:  # Streamed: an intro video is never read into memory at once.
            digest = hashlib.file_digest(stream, "sha256").hexdigest()[:10]
        folder = self.kit_folder(kit["id"]) / subfolder
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{digest}-{source_path.name}"
        target = folder / name
        if not target.exists():
            shutil.copy2(source_path, target)
        return f"{subfolder}/{name}"

    def add_media(self, kit: dict, group: str, key: str, path, *, probe, check=None) -> dict:
        """Put a picture or video in a kit slot - logos (role), intro / outro (aspect) - and return its record. The
        file is probed (probe(path) -> Source), copied into the kit and content-checked at its kit path
        (check(path, media_type, duration_ms) -> Verdict): a blocked file is refused, a held one raises HeldMedia."""
        if not ((group == "logos" and key in LOGO_ROLES) or (group in ("intro", "outro") and key in ASPECTS)):
            raise BrandKitError("Unknown Brand Kit slot.")
        source = probe(path)
        allowed = ("Image",) if group == "logos" else ("Video", "Image")
        if source.media_type not in allowed:
            raise BrandKitError("A logo must be a picture (PNG with transparency works best)." if group == "logos"
                                else "An intro or outro must be a video or a picture.")
        file_in_kit = self.add_file(kit, path)
        record = media_record(source, file_in_kit)
        target = self.kit_folder(kit["id"]) / file_in_kit
        if check is not None:
            verdict = check(target, source.media_type, record["duration_ms"])
            if verdict.status == "blocked":
                raise BrandKitError(f"{Path(path).name} cannot be used: Cutroom does not edit nude or sexually "
                                    "explicit content (content policy).")
            if not verdict.usable:
                raise HeldMedia(f"The content check is unsure about {Path(path).name}.", str(target), group, key,
                                record)
        return self.place(kit, group, key, record)

    @staticmethod
    def place(kit: dict, group: str, key: str, record: dict | None) -> dict | None:
        """Put a media record (or None to clear the slot) in a kit slot; the caller saves the kit."""
        if record is not None:
            _check_record(record, f"{group} {key}")
        kit[group][key] = deepcopy(record)
        return record

    def add_font(self, kit: dict, role: str, path, licence: str) -> dict:
        """Copy a font file (Urdu and Arabic fonts included) into the kit for a role; its family comes from the
        file. Needs the Qt application."""
        if role not in FONT_ROLES:
            raise BrandKitError("Unknown font role.")
        if Path(path).suffix.lower() not in FONT_SUFFIXES:
            raise BrandKitError("Choose a .ttf, .otf or .ttc font file.")
        file_in_kit = self.add_file(kit, path, "fonts")
        families = register_fonts([self.kit_folder(kit["id"]) / file_in_kit])
        if not families:
            raise BrandKitError(f"{Path(path).name} could not be read as a font.")
        kit["fonts"][role] = {"family": families[0], "file": file_in_kit,
                              "licence": (licence or "").strip()[:200] or "licence not recorded"}
        return kit["fonts"][role]

    def duplicate(self, kit_id: str, name: str) -> dict:
        kit = self.get(kit_id)
        copy = deepcopy(kit)
        copy.update(id=uuid.uuid4().hex[:12], name=(name or kit["name"] + " copy").strip()[:80], version=1)
        shutil.copytree(self.kit_folder(kit_id), self.kit_folder(copy["id"]))
        return self.save(copy, bump=False)

    def delete(self, kit_id: str) -> None:
        """Remove a kit from the list. Its files stay, so projects that used its intro, outro or logo keep them."""
        path = self.kit_folder(kit_id) / "kit.json"
        if path.exists():
            os.replace(path, path.with_name(f"kit.deleted-{time.strftime('%Y%m%d-%H%M%S')}.json"))

    @staticmethod
    def files_of(kit: dict) -> list[str]:
        """The kit's own files (relative paths) that its slots and fonts use."""
        files = [record["file"] for record in kit["logos"].values() if record]
        files += [record["file"] for group in ("intro", "outro") for record in kit[group].values() if record]
        files += [font["file"] for font in kit["fonts"].values() if font.get("file")]
        return [file for file in dict.fromkeys(files) if not Path(file).is_absolute()]

    def export_zip(self, kit_id: str, target) -> Path:
        """One .zip with the kit, the files it uses and a README naming each font's licence."""
        kit = self.get(kit_id)
        folder = self.kit_folder(kit_id)
        target = Path(target)
        if target.suffix.lower() != ".zip":
            target = target.with_suffix(".zip")
        licences = "\n".join(f"- {role}: {font['family']} ({font.get('licence') or 'licence not recorded'})"
                             for role, font in kit["fonts"].items())
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("brand-kit/kit.json", json.dumps(kit, indent=1, ensure_ascii=False))
            for file in self.files_of(kit):
                if (folder / file).is_file():
                    bundle.write(folder / file, f"brand-kit/{file}")
            bundle.writestr("brand-kit/README.txt", f"Cutroom Brand Kit: {kit['name']} (version {kit['version']})\n\n"
                                                    f"Fonts and their licences:\n{licences}\n")
        return target

    MAX_IMPORT_BYTES = 4 * 1024 ** 3

    def import_zip(self, path) -> dict:
        """A kit from an exported .zip, as a new kit on this PC (a kit id already here gets a new id, so nothing is
        overwritten). The caller content-checks its media (files_of) before they are used."""
        try:
            bundle = zipfile.ZipFile(path)
        except (OSError, zipfile.BadZipFile) as error:
            raise BrandKitError("This file is not a readable .zip.") from error
        with bundle:
            try:
                kit = validate(json.loads(bundle.read("brand-kit/kit.json").decode("utf-8")))
            except KeyError as error:
                raise BrandKitError("This .zip does not hold a Cutroom Brand Kit.") from error
            members = [info for info in bundle.infolist() if info.filename.startswith("brand-kit/")
                       and not info.is_dir() and info.filename not in ("brand-kit/kit.json", "brand-kit/README.txt")]
            if sum(info.file_size for info in members) > self.MAX_IMPORT_BYTES:
                raise BrandKitError("This kit's files are larger than 4 GB.")
            for info in members:
                relative = Path(info.filename[len("brand-kit/"):])
                if relative.is_absolute() or ".." in relative.parts or relative.parts[:1] not in (("media",), ("fonts",)):
                    raise BrandKitError("The .zip contains an unsafe file path.")
            if self.kit_folder(kit["id"]).exists():
                kit["id"] = uuid.uuid4().hex[:12]  # Never overwrite a kit (even a deleted one) on this PC.
            folder = self.kit_folder(kit["id"])
            for info in members:
                target = folder / info.filename[len("brand-kit/"):]
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(info) as source, open(target, "wb") as written:
                    shutil.copyfileobj(source, written)
        missing = [file for file in self.files_of(kit) if not (folder / file).is_file()]
        if missing:
            raise BrandKitError(f"The kit's .zip is missing {len(missing)} of its files ({Path(missing[0]).name}).")
        return self.save(kit, bump=False)


__all__ = ["ASPECTS", "BrandKitError", "BrandKitStore", "COLOR_ROLES", "CORNERS", "FONT_ROLES", "HeldMedia",
           "LOGO_ROLES", "STYLE_DEFAULTS", "STYLE_ROLES", "WATERMARK_DEFAULTS", "aspect_of", "composition_role",
           "font_files", "graphic_role", "media_record", "new_kit", "register_fonts", "resolved", "style_composition",
           "style_graphic", "validate", "watermark_box"]
