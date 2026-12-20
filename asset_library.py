"""Module 4 asset library: searchable presets/templates + imported LUTs/images, and since step 12
(the Asset Hub extension, docs/ASSET_HUB.md) video and audio too.

Imported files are COPIED into <data_dir>/library/<kind>s/ (originals are only
read) and described in library/assets.json with provenance: where it came
from, author, licence and URL, and since step 12 the credit line the licence
asks for, the licence's URL, the item's id at its source and the use it allows
("commercial" / "noncommercial" / "unknown"); a record written before step 12
reads the new fields as "". Search covers library assets and the existing
preset store (titles, effects, motion titles, transitions, captions, easing).

Since 14 November 2026 (OWNER_REQUESTS 94) the sound credits register (SoundCredits, at the end of this file)
remembers where each sound file is from and its credit text word for word, by the file's SHA-256; a sound asset
shares its provenance with it both ways.
"""

from __future__ import annotations

from datetime import datetime
import json
import os
import re
from pathlib import Path
import shutil
import tempfile
from uuid import uuid4

FORMAT = "cutroom-local-asset-library"
VERSION = 1
KINDS = {"lut": (".cube",), "image": (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"), "icon": (".svg",),
         "video": (".mp4", ".mov", ".webm", ".mkv"), "audio": (".mp3", ".wav", ".ogg", ".flac", ".m4a"),
         "lottie": (".json", ".lottie")}  # A Lottie animation (lottie_import) with its licence recorded here.
MEDIA_KINDS = ("image", "video", "audio")  # Kinds the window places in the Media Bin (apply_library_asset).
COLOR_ATTRIBUTE = re.compile(r'\b(fill|stroke)\s*=\s*"([^"]*)"')
COLOR_STYLE = re.compile(r'\b(fill|stroke)\s*:\s*([^;"\']+)')


def recolor_svg(text: str, color: str) -> str:
    """Every fill/stroke colour (not 'none' or gradient url(...)) becomes ``color``;
    the root element gets the fill too, so shapes using the default black follow."""
    def keep(value):
        value = value.strip().casefold()
        return value in ("none", "transparent") or value.startswith("url(")
    text = COLOR_ATTRIBUTE.sub(lambda m: m.group(0) if keep(m.group(2)) else f'{m.group(1)}="{color}"', text)
    text = COLOR_STYLE.sub(lambda m: m.group(0) if keep(m.group(2)) else f"{m.group(1)}:{color}", text)
    return re.sub(r"<svg\b", f'<svg fill="{color}"', text, count=1)
PROVENANCE_FIELDS = ("source", "author", "license", "url", "credit", "licence_url", "source_id", "use")
MAX_BYTES = 200 * 1024 * 1024
COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def provenance_of(record) -> dict:
    """Every provenance field of a record, missing ones as "" (records written before step 12 lack the new four)."""
    stored = record.get("provenance") or {}
    return {key: str(stored.get(key, "") or "") for key in PROVENANCE_FIELDS}


class AssetLibrary:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir) / "library"
        self.root.mkdir(parents=True, exist_ok=True)
        self.index = self.root / "assets.json"

    def _read(self):
        try:
            data = json.loads(self.index.read_text(encoding="utf-8"))
            if data.get("format") == FORMAT and data.get("version") == VERSION:
                for record in data.get("assets", []):
                    record["provenance"] = provenance_of(record)  # Older records: the new fields read as "".
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {"format": FORMAT, "version": VERSION, "assets": []}

    def _write(self, data):
        descriptor, name = tempfile.mkstemp(prefix=".assets.", suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2, ensure_ascii=False)
            os.replace(name, self.index)
        finally:
            Path(name).unlink(missing_ok=True)

    def assets(self):
        return list(self._read()["assets"])

    def get(self, ident) -> dict:
        """The record of one asset by id; ValueError when the library does not hold it."""
        record = next((a for a in self._read()["assets"] if a["id"] == ident), None)
        if record is None:
            raise ValueError("That asset is no longer in the library.")
        return record

    def path(self, asset) -> Path:
        """Where the library keeps an asset's copy: by record, or (step 12, as api.asset_library.path) by id."""
        if isinstance(asset, str):
            asset = self.get(asset)
        return self.root / asset["file"]

    def add(self, path, kind, name: str = "", tags=(), provenance=None) -> dict:
        """import_file with the shape of api.asset_library.add (step 12), so an extension's fixture may hold a core
        AssetLibrary of its own where the window gives it the api's."""
        return self.import_file(path, kind, name=str(name or "").strip() or None, tags=list(tags or ()),
                                provenance=provenance)

    def import_file(self, path, kind, *, name=None, tags=(), provenance=None, generation=None):
        """Copy a file into the library as a ``kind`` asset (lut, image, icon, video, audio) and return its record.
        Icons and LUTs are checked for their format; pictures, video and audio are copied as they are.
        ``generation`` (generate.py, 13 November 2026): what made a generated file - provider, model id, prompt,
        date, quality, cost - kept as the record's "generation" beside its provenance (licence "Generated")."""
        source = Path(path)
        if kind not in KINDS or source.suffix.lower() not in KINDS[kind]:
            raise ValueError(f"Choose a {' / '.join(KINDS.get(kind, ()))} file for a {kind} asset.")
        if not source.is_file() or source.stat().st_size > MAX_BYTES:
            raise ValueError("The file is missing or larger than 200 MB.")
        if kind == "icon":
            from PySide6.QtCore import QByteArray
            from PySide6.QtSvg import QSvgRenderer
            text = source.read_text(encoding="utf-8", errors="replace")
            if "<script" in text.casefold() or not QSvgRenderer(QByteArray(text.encode("utf-8"))).isValid():
                raise ValueError("This SVG cannot be used as an icon (invalid or contains scripts).")
        if kind == "lut":
            head = source.read_text(encoding="utf-8", errors="replace")[:4000].upper()
            if "LUT_3D_SIZE" not in head:
                raise ValueError("This .cube file has no LUT_3D_SIZE line; only 3D LUTs are supported.")
        if kind == "lottie":
            from lottie_import import read_animation
            read_animation(source)  # LottieError (a ValueError) in plain words when it is not a Lottie.
        provenance = {key: str((provenance or {}).get(key, ""))[:500] for key in PROVENANCE_FIELDS}
        ident = uuid4().hex
        folder = self.root / f"{kind}s"
        folder.mkdir(exist_ok=True)
        target = folder / f"{ident}{source.suffix.lower()}"
        shutil.copyfile(source, target)  # Copy only; the original is never moved or changed.
        record = {"id": ident, "kind": kind, "name": (name or source.stem)[:120], "file": f"{kind}s/{target.name}",
                  "original_name": source.name, "tags": [str(t)[:40] for t in tags][:20], "provenance": provenance,
                  "added": datetime.now().isoformat(timespec="seconds")}
        if generation:
            record["generation"] = {str(key)[:40]: (value if isinstance(value, (int, float, bool)) else
                                                    str(value)[:2000]) for key, value in dict(generation).items()}
        if kind == "audio":
            self._share_sound_credit(target, record)
        data = self._read()
        data["assets"].append(record)
        self._write(data)
        return record

    def _share_sound_credit(self, copy: Path, record: dict) -> None:
        """A sound asset and the sound credits register (SoundCredits) share what is known: a provenance with a
        credit or a licence is remembered by the file's SHA-256 (Publishing finds it there); a file the register
        knows already fills an empty provenance (where it is from, the licence, the credit word for word)."""
        provenance = record["provenance"]
        credits = SoundCredits(self.root.parent)
        try:
            digest = credits.sha_of(copy)
            known = credits.get(digest)
            if known is None and (provenance["credit"] or provenance["license"]):
                credits.remember(digest, origin_of_provenance(provenance), credit=provenance["credit"],
                                 licence=provenance["license"], name=record["name"], title=record["name"],
                                 artist=provenance["author"], url=provenance["url"])
            elif known is not None and not any(provenance.values()):
                provenance.update({"source": SOUND_ORIGINS.get(known["origin"], ""), "license": known["licence"],
                                   "credit": known["credit"][:500], "url": known.get("url", "")[:500]})
        except (OSError, ValueError):
            pass  # The register is a help: the asset is kept without it.

    def update(self, ident, *, name=None, tags=None, provenance=None):
        data = self._read()
        record = next((a for a in data["assets"] if a["id"] == ident), None)
        if record is None:
            raise ValueError("That asset is no longer in the library.")
        if name is not None:
            record["name"] = str(name)[:120] or record["name"]
        if tags is not None:
            record["tags"] = [str(t).strip()[:40] for t in tags if str(t).strip()][:20]
        if provenance is not None:
            record["provenance"] = {key: str(provenance.get(key, ""))[:500] for key in PROVENANCE_FIELDS}
        self._write(data)
        return record

    def derive_image(self, ident, *, crop=None, size=None, name=None):
        """New library image cut/scaled from an image asset (the original asset stays).

        ``crop`` = (x, y, width, height) in source pixels; ``size`` = (width, height)
        of the result (smooth scaling). Saved as PNG so transparency is kept.
        Provenance (source/author/licence/url) and tags are inherited; the record
        notes what it was derived from."""
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QImage
        data = self._read()
        record = next((a for a in data["assets"] if a["id"] == ident), None)
        if record is None or record["kind"] != "image":
            raise ValueError("Choose an image asset from the library.")
        image = QImage(str(self.root / record["file"]))
        if image.isNull():
            raise ValueError("The library image could not be read.")
        if crop is not None:
            x, y, width, height = (int(v) for v in crop)
            if width < 1 or height < 1 or x < 0 or y < 0 or x + width > image.width() or y + height > image.height():
                raise ValueError(f"The crop must stay inside the {image.width()} x {image.height()} image.")
            image = image.copy(QRect(x, y, width, height))
        if size is not None:
            width, height = (int(v) for v in size)
            if not (1 <= width <= 16384 and 1 <= height <= 16384):
                raise ValueError("Choose a size from 1 to 16384 pixels.")
            image = image.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        if crop is None and size is None:
            raise ValueError("Choose a crop, a new size, or both.")
        new_id = uuid4().hex
        target = self.root / "images" / f"{new_id}.png"
        target.parent.mkdir(exist_ok=True)
        if not image.save(str(target), "PNG"):
            raise ValueError("The new image could not be written.")
        derived = {"id": new_id, "kind": "image",
                   "name": (name or f"{record['name']} ({image.width()}x{image.height()})")[:120],
                   "file": f"images/{target.name}", "original_name": record.get("original_name", ""),
                   "tags": list(record.get("tags", [])), "provenance": dict(record.get("provenance", {})),
                   "derived_from": record["id"], "added": datetime.now().isoformat(timespec="seconds")}
        data["assets"].append(derived)
        self._write(data)
        return derived

    def recolor_icon(self, ident, color: str, size: int, *, name=None):
        """New transparent PNG image asset: the SVG icon in one colour at ``size`` px wide."""
        from PySide6.QtCore import QByteArray, Qt
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtSvg import QSvgRenderer
        data = self._read()
        record = next((a for a in data["assets"] if a["id"] == ident), None)
        if record is None or record["kind"] != "icon":
            raise ValueError("Choose an SVG icon from the library.")
        if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("Colours are #RRGGBB.")
        if type(size) is not int or not 8 <= size <= 4096:
            raise ValueError("Choose an icon size from 8 to 4096 pixels.")
        text = recolor_svg((self.root / record["file"]).read_text(encoding="utf-8", errors="replace"), color)
        renderer = QSvgRenderer(QByteArray(text.encode("utf-8")))
        if not renderer.isValid():
            raise ValueError("The icon could not be read.")
        box = renderer.viewBoxF()
        height = max(1, round(size * box.height() / box.width())) if box.width() > 0 else size
        image = QImage(size, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter)
        painter.end()
        new_id = uuid4().hex
        target = self.root / "images" / f"{new_id}.png"
        target.parent.mkdir(exist_ok=True)
        if not image.save(str(target), "PNG"):
            raise ValueError("The icon image could not be written.")
        derived = {"id": new_id, "kind": "image", "name": (name or f"{record['name']} {color} {size}px")[:120],
                   "file": f"images/{target.name}", "original_name": record.get("original_name", ""),
                   "tags": list(record.get("tags", [])), "provenance": dict(record.get("provenance", {})),
                   "derived_from": record["id"], "added": datetime.now().isoformat(timespec="seconds")}
        data["assets"].append(derived)
        self._write(data)
        return derived

    def recolor_image(self, ident, color: str, *, name=None):
        """New library image: the raster picture in one colour (step 12, a raster icon's "recolour"). Every pixel
        keeps its brightness and its transparency and takes the colour's hue and saturation, so a black, white or
        grey icon comes out in the colour (a plain hue rotation would leave those unchanged) and a shaded one keeps
        its shading. Saved as PNG; provenance and tags are inherited, the record notes what it was derived from."""
        from PySide6.QtGui import QImage
        import numpy as np
        data = self._read()
        record = next((a for a in data["assets"] if a["id"] == ident), None)
        if record is None or record["kind"] != "image":
            raise ValueError("Choose an image asset from the library.")
        if not isinstance(color, str) or not COLOR.fullmatch(color):
            raise ValueError("Colours are #RRGGBB.")
        image = QImage(str(self.root / record["file"])).convertToFormat(QImage.Format.Format_RGBA8888)
        if image.isNull():
            raise ValueError("The library image could not be read.")
        width, height = image.width(), image.height()
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(height, image.bytesPerLine() // 4, 4)[:, :width, :]
        target = np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
        unit = target / max(1.0, float(target.max()))  # The colour at full brightness, as a factor per channel.
        brightness = pixels[:, :, :3].max(axis=2).astype(np.float32)
        result = np.empty((height, width, 4), dtype=np.uint8)
        result[:, :, :3] = np.clip(brightness[:, :, None] * unit[None, None, :] + 0.5, 0, 255).astype(np.uint8)
        result[:, :, 3] = pixels[:, :, 3]
        tinted = QImage(result.tobytes(), width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
        new_id = uuid4().hex
        target_path = self.root / "images" / f"{new_id}.png"
        target_path.parent.mkdir(exist_ok=True)
        if not tinted.save(str(target_path), "PNG"):
            raise ValueError("The recoloured image could not be written.")
        derived = {"id": new_id, "kind": "image", "name": (name or f"{record['name']} {color}")[:120],
                   "file": f"images/{target_path.name}", "original_name": record.get("original_name", ""),
                   "tags": list(record.get("tags", [])), "provenance": dict(record.get("provenance", {})),
                   "derived_from": record["id"], "added": datetime.now().isoformat(timespec="seconds")}
        data["assets"].append(derived)
        self._write(data)
        return derived

    def variants(self, ident) -> list:
        """Assets derived from this one (crop/resize copies, recoloured icons), oldest first."""
        return [a for a in self.assets() if a.get("derived_from") == ident]

    def remove(self, ident):
        """Remove the library COPY only (projects already using it keep their path)."""
        data = self._read()
        record = next((a for a in data["assets"] if a["id"] == ident), None)
        if record is None:
            raise ValueError("That asset is no longer in the library.")
        target = (self.root / record["file"]).resolve()
        if self.root.resolve() in target.parents:
            target.unlink(missing_ok=True)
        data["assets"] = [a for a in data["assets"] if a["id"] != ident]
        self._write(data)

    def search(self, query="", presets=(), kinds=None):
        """Entries matching all words of the query in name/kind/tags/provenance."""
        words = [w for w in str(query).casefold().split() if w]
        results = []
        assets = self.assets()
        names = {asset["id"]: asset["name"] for asset in assets}
        variant_count = {}
        for asset in assets:
            if asset.get("derived_from"):
                variant_count[asset["derived_from"]] = variant_count.get(asset["derived_from"], 0) + 1
        for asset in assets:
            parent = names.get(asset.get("derived_from", ""), "")
            relation = (f"Variant of {parent}" if asset.get("derived_from") else "") + (
                f"{'; ' if asset.get('derived_from') else ''}{variant_count[asset['id']]} variant(s)"
                if asset["id"] in variant_count else "")
            text = " ".join([asset["name"], asset["kind"], asset.get("original_name", ""), *asset.get("tags", []),
                             *asset.get("provenance", {}).values(), relation, "variant" if relation else ""]).casefold()
            if (kinds is None or asset["kind"] in kinds) and all(w in text for w in words):
                missing = not self.path(asset).is_file()
                results.append({"type": "asset", "kind": asset["kind"], "id": asset["id"], "name": asset["name"],
                                "detail": ("MISSING FILE - re-import. " if missing else "")
                                + "; ".join(part for part in (relation, ", ".join(
                                    f"{k}: {v}" for k, v in asset.get("provenance", {}).items() if v)) if part),
                                "missing": missing})
        for preset in presets:
            text = " ".join([preset.name, preset.kind, *preset.tags]).casefold()
            if (kinds is None or preset.kind in kinds) and all(w in text for w in words):
                results.append({"type": "preset", "kind": preset.kind, "id": preset.id, "name": preset.name,
                                "detail": ", ".join(preset.tags), "missing": False})
        return sorted(results, key=lambda r: (r["kind"], r["name"].casefold()))


# ----------------------------------------------------------------------------- where a sound is from (credits)
# OWNER_REQUESTS 94 and docs/research/youtube-audio-library-credits.md (14 November 2026): each sound file that is not
# the owner's own recording is asked once "Where is this sound from?"; the answer and the credit text he pastes WORD
# FOR WORD are remembered by the file's SHA-256 in <data>/library/sound_credits.json, so the same file in another
# project (or its copy in the asset library) is known at once. Publishing adds every required credit of the sounds a
# video uses to its description and blocks the upload when one is missing, or when the licence does not allow the
# use (non-commercial on a monetised channel, no-derivatives in any video).
SOUND_ORIGINS = {
    "own": "My own recording",
    "youtube_free": "YouTube Audio Library - no credit needed",
    "youtube_credit": "YouTube Audio Library - credit needed",
    "pixabay": "Pixabay",
    "fma": "Free Music Archive",
    "ccmixter": "ccMixter",
    "other": "Other",
}
# The licence a Free Music Archive, ccMixter or other sound may carry (the owner picks one, or the pasted credit
# names it). "Not sure" is allowed: Publishing then reminds him.
SOUND_LICENCES = ("Not sure", "CC0", "CC BY", "CC BY-SA", "CC BY-NC", "CC BY-ND", "CC BY-NC-SA", "CC BY-NC-ND")
FIXED_LICENCES = {"own": "Own recording", "youtube_free": "YouTube Audio Library license",
                  "pixabay": "Pixabay Content License"}
CHOSEN_LICENCE = ("fma", "ccmixter", "other")    # The origins whose licence the owner picks.
NO_CREDIT_TEXT = ("own", "youtube_free")         # The origins that need no credit text box.
MONETISED = True            # The owner's channel is monetised (decision 59, 14 November 2026).
CC_BY_EDITED = "Music trimmed and mixed for this video."  # CC BY 4.0, 1(a): music synced to a video is adapted.
CREDITS_FORMAT = "cutroom-local-sound-credits"
_CC_URL = re.compile(r"creativecommons\.org/(?:licen[cs]es/([a-z-]+)|publicdomain/zero)")


def licence_from_credit(text: str) -> str:
    """The Creative Commons licence a pasted credit names ("CC BY", "CC BY-NC-SA", "CC0" ...), "" when none: its
    licence link first, else its words ("Attribution", "NonCommercial", "NoDerivatives", "ShareAlike")."""
    lowered = str(text or "").casefold()
    found = _CC_URL.search(lowered)
    if found:
        if found.group(1) is None:
            return "CC0"
        parts = [part for part in found.group(1).split("-") if part in ("by", "nc", "nd", "sa")]
        if parts and parts[0] == "by":
            return "CC " + "-".join(part.upper() for part in parts)
    if "creative commons" not in lowered and "cc by" not in lowered and "cc-by" not in lowered:
        return ""
    joined = re.sub(r"[\s_-]+", "", lowered)
    spaced = f" {re.sub(r'[^a-z0-9]+', ' ', lowered)} "
    licence = "CC BY"
    if "noncommercial" in joined or " nc " in spaced:
        licence += "-NC"
    if "noderivatives" in joined or "noderivs" in joined or " nd " in spaced:
        licence += "-ND"
    if "sharealike" in joined or " sa " in spaced:
        licence += "-SA"
    return licence


def sound_licence(origin: str, licence: str = "", credit: str = "") -> str:
    """The licence a sound of this origin carries: fixed for his own recordings, the Audio Library's standard
    licence and Pixabay; for a credit-needed Audio Library track the pasted credit's (CC BY when it names none);
    else the licence he picked or the credit names ("Not sure" when neither)."""
    if origin in FIXED_LICENCES:
        return FIXED_LICENCES[origin]
    named = licence_from_credit(credit)
    if origin == "youtube_credit":
        return named or "CC BY"
    chosen = str(licence or "").strip()
    return chosen if chosen and chosen != "Not sure" else (named or "Not sure")


def credit_needed(record) -> bool:
    """Whether the sound's licence asks for a credit line: a credit-needed Audio Library track or any CC BY licence."""
    record = record or {}
    return record.get("origin") == "youtube_credit" or str(record.get("licence", "")).startswith("CC BY")


def needs_origin(record) -> bool:
    """Whether a sound is asked where it is from at import: never recorded, or it needs a credit and none was
    pasted (importing it again is how a missing credit is added)."""
    return record is None or (credit_needed(record) and not str(record.get("credit", "")).strip())


def licence_refusal(record, monetised: bool = MONETISED) -> str:
    """Why the sound may not be used (a plain sentence), "" when it may: a no-derivatives licence never goes into a
    video; a non-commercial one not on a monetised channel."""
    licence = str((record or {}).get("licence", ""))
    name = str((record or {}).get("name", "") or "This sound")
    if "-ND" in licence:
        return (f"'{name}' is licensed {licence}: no-derivatives music may not be put in a video at all. Replace it "
                "with another sound.")
    if "-NC" in licence and monetised:
        return (f"'{name}' is licensed {licence}: non-commercial use only, and your channel is monetised. Replace it "
                "with another sound.")
    return ""


class SoundCredits:
    """The register of where each sound file is from, by SHA-256 (<data>/library/sound_credits.json): {"sounds":
    {sha256: record}, "files": {path: {"size", "mtime_ns", "sha256"}}} - the second only saves hashing a file
    again. A record: origin (SOUND_ORIGINS), licence, credit (exactly as pasted), name, title, artist, url, date."""

    def __init__(self, data_dir):
        self.path = Path(data_dir) / "library" / "sound_credits.json"

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("format") == CREDITS_FORMAT and isinstance(data.get("sounds"), dict):
                if not isinstance(data.get("files"), dict):
                    data["files"] = {}
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {"format": CREDITS_FORMAT, "version": 1, "sounds": {}, "files": {}}

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(prefix=".sound_credits.", suffix=".tmp", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2, ensure_ascii=False)
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)

    def sha_of(self, path) -> str:
        """The file's SHA-256 (remembered by path, size and modification time, so a big file is read once)."""
        from checksums import file_sha256
        source = Path(path)
        stat = source.stat()
        key = os.path.normcase(os.path.abspath(source))
        known = self._read()["files"].get(key) or {}
        if known.get("size") == stat.st_size and known.get("mtime_ns") == stat.st_mtime_ns and known.get("sha256"):
            return str(known["sha256"])
        digest = file_sha256(source)
        data = self._read()
        data["files"][key] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest}
        self._write(data)
        return digest

    def get(self, sha256: str) -> dict | None:
        record = self._read()["sounds"].get(str(sha256 or "").lower())
        return dict(record) if isinstance(record, dict) else None

    def for_file(self, path) -> dict | None:
        """The record of a file, None when its origin was never recorded (or the file cannot be read)."""
        try:
            return self.get(self.sha_of(path))
        except OSError:
            return None

    def remember(self, sha256: str, origin: str, *, credit: str = "", licence: str = "", name: str = "",
                 title: str = "", artist: str = "", url: str = "") -> dict:
        """Record where a sound is from. The credit is kept word for word (only its outer blank lines dropped)."""
        if origin not in SOUND_ORIGINS:
            raise ValueError(f"Where a sound is from is one of: {', '.join(SOUND_ORIGINS.values())}.")
        digest = str(sha256 or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("A sound is remembered by its SHA-256 (64 hexadecimal characters).")
        text = str(credit or "").replace("\r\n", "\n").strip("\n").rstrip()[:4000]
        record = {"origin": origin, "licence": sound_licence(origin, licence, text), "credit": text,
                  "name": str(name or "")[:200], "title": str(title or "")[:200], "artist": str(artist or "")[:200],
                  "url": str(url or "")[:500], "date": datetime.now().isoformat(timespec="seconds")}
        data = self._read()
        data["sounds"][digest] = record
        self._write(data)
        return dict(record)

    def remember_file(self, path, origin: str, **fields) -> dict:
        name = fields.pop("name", "") or Path(path).name
        return self.remember(self.sha_of(path), origin, name=name, **fields)


def origin_of_provenance(provenance: dict) -> str:
    """The SOUND_ORIGINS key an asset's provenance points to (the Asset Hub's source name), "other" otherwise."""
    source = str((provenance or {}).get("source", "")).casefold().replace(" ", "")
    if "pixabay" in source:
        return "pixabay"
    if "freemusicarchive" in source:
        return "fma"
    if "ccmixter" in source:
        return "ccmixter"
    if "youtube" in source:
        return "youtube_credit" if str(provenance.get("credit", "")).strip() else "youtube_free"
    return "other"


def credit_lines(records) -> list[str]:
    """The description's credit lines of the sounds a video uses (records of SoundCredits): each pasted credit word
    for word, once, in order; then CC_BY_EDITED when one of them is CC BY (the music is edited into the video)."""
    lines, edited = [], False
    for record in records:
        text = str((record or {}).get("credit", "") or "").strip()
        if not text or (record or {}).get("origin") == "own" or text in lines:
            continue
        lines.append(text)
        edited = edited or str(record.get("licence", "")).startswith("CC BY")
    return lines + [CC_BY_EDITED] if edited else lines


def ask_sound_origin(parent, name: str):
    """"Where is this sound from?" for one file: the origins, a licence box (Free Music Archive, ccMixter, other)
    and a box for the credit text pasted word for word (needed for "credit needed"). Returns {"origin", "licence",
    "credit"} or None (Not Now)."""
    from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout
    from ui_kit import hint
    dialog = QDialog(parent)
    dialog.setWindowTitle("Where Is This Sound From?")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(f"Where is {name} from?"))
    origin_box = QComboBox()
    origin_box.setAccessibleName("Where the sound is from")
    for key, title in SOUND_ORIGINS.items():
        origin_box.addItem(title, key)
    layout.addWidget(origin_box)
    licence_label = QLabel("Licence (it is on the sound's page):")
    licence_box = QComboBox()
    licence_box.setAccessibleName("Licence")
    licence_box.addItems(SOUND_LICENCES)
    layout.addWidget(licence_label)
    layout.addWidget(licence_box)
    credit_label = QLabel("Credit text (paste it exactly, for example from YouTube Audio Library's Copy button):")
    credit_box = QPlainTextEdit()
    credit_box.setAccessibleName("Credit text")
    layout.addWidget(credit_label)
    layout.addWidget(credit_box)
    note = hint("")
    layout.addWidget(note)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Remember")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Not Now")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def refresh(_index=0) -> None:
        origin = origin_box.currentData()
        licence_label.setVisible(origin in CHOSEN_LICENCE)
        licence_box.setVisible(origin in CHOSEN_LICENCE)
        credit_label.setVisible(origin not in NO_CREDIT_TEXT)
        credit_box.setVisible(origin not in NO_CREDIT_TEXT)
        note.setText("This sound needs its credit in the description: paste the text." if origin == "youtube_credit"
                     else "Cutroom asks once for each file. Publishing adds any credit to the description.")
    origin_box.currentIndexChanged.connect(refresh)
    refresh()
    dialog.origin_box, dialog.licence_box, dialog.credit_box = origin_box, licence_box, credit_box
    answer = None
    if dialog.exec() == QDialog.DialogCode.Accepted:
        origin = origin_box.currentData()
        answer = {"origin": origin, "licence": licence_box.currentText() if origin in CHOSEN_LICENCE else "",
                  "credit": credit_box.toPlainText() if origin not in NO_CREDIT_TEXT else ""}
    dialog.deleteLater()
    return answer
