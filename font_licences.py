"""Fonts and their licences (the owner's decisions Q19 and P11 of 12 November 2026).

Every installed font is shown; a font whose licence is not known to allow embedding and sharing carries a warning,
and a style package (style_package.py) carries a font file only where its licence allows sharing it - otherwise only
the font's name and an alternative.

What Windows fonts carry (read here with a small parser of the font file, no new dependency):

  OS/2 table, fsType   The font maker's embedding permission (OpenType specification): 0 = installable (may be
                       embedded and installed), bit 1 (0x0002) = restricted (may not be embedded), bit 2 (0x0004) =
                       preview and print only, bit 3 (0x0008) = editable; bit 8 (0x0100) = no subsetting, bit 9
                       (0x0200) = bitmap embedding only. Almost every font sets it; it is reliable for EMBEDDING.
  name table           ID 1 / 16 the family, ID 2 / 17 the style, ID 0 the copyright, ID 8 the maker, ID 13 the
                       licence description and ID 14 the licence's web address. Many fonts (all of Microsoft's) leave
                       13 empty or say "you may use this font as permitted by the EULA".

Embedding is not sharing: an installable font may be put inside a PDF or a video's title, but copying the font
FILE to someone else is redistribution. So a file goes into a package only when its licence text (ID 13 or 14)
names a licence known to allow redistribution (SIL Open Font License, Apache, Ubuntu Font Licence, GUST, Bitstream
Vera, a GPL with the font exception, MIT, public domain / CC0) AND its fsType does not forbid embedding. Everything
else keeps its file at home and travels as a name with an open alternative (ALTERNATIVES).

Bitmap fonts (.fon) carry no OS/2 table: they are listed as "licence not known".
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import struct

FONT_SUFFIXES = {".ttf", ".otf", ".ttc", ".otc"}
MAX_FONT_BYTES = 64 * 1024 * 1024  # A font file larger than this is not read (no real font is near it).

# fsType bits (OpenType OS/2 table)
RESTRICTED, PREVIEW_PRINT, EDITABLE, NO_SUBSETTING, BITMAP_ONLY = 0x0002, 0x0004, 0x0008, 0x0100, 0x0200

OPEN_LICENCES = (  # (pattern in the licence text, the licence's short name)
    (r"open\s*font\s*licen[cs]e|\bOFL\b|scripts\.sil\.org/OFL|openfontlicense\.org", "SIL Open Font License"),
    (r"apache\s+licen[cs]e|apache\.org/licenses", "Apache License"),
    (r"ubuntu\s+font\s+licen[cs]e", "Ubuntu Font Licence"),
    (r"gust\s+font\s+licen[cs]e", "GUST Font License"),
    (r"bitstream\s+vera|dejavu\s+fonts?\s+licen[cs]e", "Bitstream Vera licence"),
    (r"font\s+exception|GPL.*with.*font", "GPL with the font exception"),
    (r"\bMIT\s+licen[cs]e", "MIT License"),
    (r"public\s+domain|\bCC0\b|creativecommons\.org/publicdomain", "public domain"),
)

ALTERNATIVES = {  # Common fonts that may not be shared -> a free font that looks close (each under the OFL/Apache).
    "arial": "Liberation Sans", "helvetica": "Liberation Sans", "arial narrow": "Liberation Sans Narrow",
    "times new roman": "Liberation Serif", "times": "Liberation Serif", "courier new": "Liberation Mono",
    "calibri": "Carlito", "cambria": "Caladea", "segoe ui": "Noto Sans", "verdana": "DejaVu Sans",
    "tahoma": "DejaVu Sans", "georgia": "Gelasio", "trebuchet ms": "Fira Sans", "impact": "Anton",
    "comic sans ms": "Comic Neue", "consolas": "Fira Mono", "franklin gothic": "Libre Franklin",
    "gill sans": "Cabin", "futura": "Jost", "century gothic": "Questrial", "garamond": "EB Garamond",
    "book antiqua": "TeX Gyre Pagella", "palatino linotype": "TeX Gyre Pagella", "bahnschrift": "Barlow",
    "candara": "Cabin", "corbel": "Open Sans", "constantia": "Noto Serif", "sitka": "Noto Serif",
    "arabic typesetting": "Amiri", "traditional arabic": "Amiri", "simplified arabic": "Noto Naskh Arabic",
    "sakkal majalla": "Amiri", "urdu typesetting": "Noto Nastaliq Urdu", "jameel noori nastaleeq": "Noto Nastaliq Urdu",
    "segoe ui historic": "Noto Sans", "segoe ui emoji": "Noto Color Emoji", "segoe ui symbol": "Noto Sans Symbols",
}


@dataclass
class FontInfo:
    family: str
    style: str
    full_name: str
    path: str
    index: int = 0              # The face's number inside a collection (.ttc)
    fs_type: int | None = None  # None: the file has no OS/2 table
    licence: str = ""           # name ID 13
    licence_url: str = ""       # name ID 14
    copyright: str = ""         # name ID 0
    maker: str = ""             # name ID 8

    @property
    def open_licence(self) -> str:
        """The short name of the free licence its licence text names, or ""."""
        return open_licence(f"{self.licence} {self.licence_url}")

    @property
    def embedding(self) -> str:
        return embedding(self.fs_type)

    @property
    def shareable(self) -> bool:
        """May the file go into a style package (sent to someone else)?"""
        return bool(self.open_licence) and self.embedding in ("installable", "editable")

    def status(self) -> tuple[bool, str]:
        """(warning, the words): what the licence allows, in plain words."""
        return status(self)


# Words of a closed licence: they win over an open licence the same text names for a part of the font (Microsoft's
# fonts name the MIT licence for their Hebrew layout code, yet say "Any other use is prohibited").
CLOSED_WORDS = (r"any\s+other\s+use\s+is\s+prohibited", r"microsoft\s+supplied\s+font", r"\bEULA\b",
                r"end[\s-]+user\s+licen[cs]e\s+agreement", r"may\s+not\s+be\s+(re)?distributed",
                r"permitted\s+by\s+the\s+licen[cs]e\s+terms", r"commercial\s+licen[cs]e")


def open_licence(text: str) -> str:
    """The short name of the free licence ``text`` names ("" when none, or when the text also has words of a closed
    licence - CLOSED_WORDS)."""
    if any(re.search(pattern, text or "", re.IGNORECASE) for pattern in CLOSED_WORDS):
        return ""
    for pattern, name in OPEN_LICENCES:
        if re.search(pattern, text or "", re.IGNORECASE):
            return name
    return ""


def embedding(fs_type: int | None) -> str:
    """"installable", "editable", "preview" (preview and print), "restricted" or "unknown" (no OS/2 table). When
    several of bits 1-3 are set (older fonts), the least restrictive applies, as the specification says."""
    if fs_type is None:
        return "unknown"
    if fs_type & 0x000F == 0:
        return "installable"
    if fs_type & EDITABLE:
        return "editable"
    if fs_type & PREVIEW_PRINT:
        return "preview"
    if fs_type & RESTRICTED:
        return "restricted"
    return "installable"  # Bit 0 alone is reserved; read as no restriction.


EMBEDDING_WORDS = {
    "installable": "embedding allowed",
    "editable": "embedding allowed (editable)",
    "preview": "embedding only to preview and print",
    "restricted": "no embedding allowed (restricted licence)",
    "unknown": "no embedding information in the file",
}


def status(info: FontInfo) -> tuple[bool, str]:
    """(warning, words) for one font face."""
    licence = info.open_licence
    words = EMBEDDING_WORDS[info.embedding]
    if info.shareable:
        return False, f"{licence}: may be shared; {words}."
    if licence:
        return True, f"{licence}, but the font maker's flags say: {words}. Not shared in style packages."
    if info.embedding in ("installable", "editable"):
        return True, (f"Licence not known to allow sharing ({words}). The file stays on this PC; packages carry "
                      "only its name.")
    return True, f"Licence not known; {words}. The file stays on this PC; packages carry only its name."


# ----------------------------------------------------------------------------- the parser
MAX_TABLE_BYTES = 1024 * 1024  # A name table is a few kilobytes; nothing larger is read.


def _faces(read) -> list[tuple[int, dict[bytes, tuple[int, int]]]]:
    """[(face number, {tag: (offset, length)})] of a font file; ``read(offset, length)`` gives its bytes. Only the
    headers are read (a large Chinese font is not read whole)."""
    head = read(0, 12)
    if len(head) < 12:
        raise ValueError("Not a font file.")
    if head[:4] == b"ttcf":
        count = min(struct.unpack_from(">I", head, 8)[0], 256)
        listed = read(12, 4 * count)
        offsets = [struct.unpack_from(">I", listed, 4 * i)[0] for i in range(len(listed) // 4)]
    else:
        offsets = [0]
    faces = []
    for number, offset in enumerate(offsets):
        header = read(offset, 12)
        if len(header) < 12:
            raise ValueError("The font is cut short.")
        version, count = struct.unpack_from(">IH", header, 0)
        if version not in (0x00010000, 0x4F54544F, 0x74727565):  # TrueType, "OTTO" (CFF), "true" (old Mac)
            raise ValueError("Not a TrueType or OpenType font.")
        directory = read(offset + 12, 16 * count)
        if len(directory) < 16 * count:
            raise ValueError("The font's table list is cut short.")
        tables = {}
        for index in range(count):
            tag, _checksum, table_offset, length = struct.unpack_from(">4sIII", directory, 16 * index)
            tables[tag] = (table_offset, length)
        faces.append((number, tables))
    return faces


def _names(data: bytes) -> dict[int, str]:
    """{name ID: text} from a name table, English (Windows, US) first, then any Windows language, then Mac Roman."""
    if len(data) < 6:
        return {}
    _format, count, strings = struct.unpack_from(">HHH", data, 0)
    found: dict[int, tuple[int, str]] = {}
    for index in range(count):
        start = 6 + index * 12
        if len(data) < start + 12:
            break
        platform, encoding, language, name_id, size, where = struct.unpack_from(">HHHHHH", data, start)
        raw = data[strings + where: strings + where + size]
        if platform == 3 and encoding in (0, 1, 10):
            text, rank = raw.decode("utf-16-be", "replace"), 0 if language == 0x0409 else 1
        elif platform == 1 and encoding == 0:
            text, rank = raw.decode("latin-1"), 2
        elif platform == 0:
            text, rank = raw.decode("utf-16-be", "replace"), 3
        else:
            continue
        text = text.replace("\x00", "").strip()
        if text and (name_id not in found or rank < found[name_id][0]):
            found[name_id] = (rank, text)
    return {name_id: text for name_id, (_rank, text) in found.items()}


def _read_faces(read, path: str) -> list[FontInfo]:
    result = []
    for number, tables in _faces(read):
        names = {}
        if b"name" in tables:
            offset, length = tables[b"name"]
            names = _names(read(offset, min(length, MAX_TABLE_BYTES)))
        fs_type = None
        if b"OS/2" in tables and tables[b"OS/2"][1] >= 10:
            raw = read(tables[b"OS/2"][0] + 8, 2)
            fs_type = struct.unpack(">H", raw)[0] if len(raw) == 2 else None
        family = names.get(16) or names.get(1) or Path(path).stem
        style = names.get(17) or names.get(2) or "Regular"
        result.append(FontInfo(family=family, style=style, full_name=names.get(4) or f"{family} {style}",
                               path=str(path), index=number, fs_type=fs_type, licence=names.get(13, "")[:4000],
                               licence_url=names.get(14, "")[:500], copyright=names.get(0, "")[:500],
                               maker=names.get(8, "")[:200]))
    return result


def read_font_bytes(data: bytes, path: str = "") -> list[FontInfo]:
    """Every face in a font file's bytes (a collection has several). Raises ValueError for anything else."""
    return _read_faces(lambda offset, length: data[offset:offset + length], path)


def read_font(path) -> list[FontInfo]:
    """Every face in a font file (ValueError / OSError when it is not one); only its headers are read."""
    path = Path(path)
    with path.open("rb") as stream:
        def read(offset, length):
            stream.seek(offset)
            return stream.read(length)
        return _read_faces(read, str(path))


# ----------------------------------------------------------------------------- installed fonts
def font_folders() -> list[Path]:
    """Where Windows keeps fonts: the system folder and this user's own fonts."""
    folders = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        folders.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    return folders


_INDEX: dict[tuple, dict[str, list[FontInfo]]] = {}


def installed_fonts(folders=None, *, refresh: bool = False) -> dict[str, list[FontInfo]]:
    """{family in lower case: [faces]} of the font files in ``folders`` (default: font_folders()). Read once per
    run (``refresh`` reads again); a file that is not a readable font is skipped."""
    folders = [Path(folder) for folder in (font_folders() if folders is None else folders)]
    key = tuple(os.path.normcase(str(folder)) for folder in folders)
    if key in _INDEX and not refresh:
        return _INDEX[key]
    index: dict[str, list[FontInfo]] = {}
    for folder in folders:
        try:
            files = sorted(path for path in folder.iterdir() if path.suffix.lower() in FONT_SUFFIXES)
        except OSError:
            continue
        for path in files:
            try:
                faces = read_font(path)
            except (OSError, ValueError, struct.error):
                continue
            for face in faces:
                index.setdefault(face.family.casefold(), []).append(face)
    _INDEX[key] = index
    return index


def family_status(family: str, index: dict[str, list[FontInfo]]) -> dict:
    """{"family", "files", "shareable", "warning", "words", "alternative"} for one family: shareable only when
    every face found is; a family with no file found (a font Qt makes up, or a bitmap font) gets a warning."""
    faces = index.get(family.casefold(), [])
    if not faces:
        return {"family": family, "files": [], "shareable": False, "warning": True,
                "words": "No font file with a licence was found for it: licence not known.",
                "alternative": alternative(family)}
    warnings = [face.status() for face in faces]
    worst = next((words for warning, words in warnings if warning), warnings[0][1])
    shareable = all(face.shareable for face in faces)
    return {"family": family, "files": sorted({face.path for face in faces}), "shareable": shareable,
            "warning": not shareable, "words": worst, "alternative": "" if shareable else alternative(family)}


def alternative(family: str) -> str:
    """A free font that looks close to ``family`` (ALTERNATIVES), else a Noto font by its kind."""
    name = (family or "").casefold().strip()
    for known in sorted(ALTERNATIVES, key=len, reverse=True):
        if name == known or name.startswith(known + " "):
            return ALTERNATIVES[known]
    if any(word in name for word in ("nastaliq", "nastaleeq", "urdu")):
        return "Noto Nastaliq Urdu"
    if any(word in name for word in ("arabic", "naskh", "kufi", "quran", "uthman")):
        return "Amiri"
    if any(word in name for word in ("mono", "code", "console", "courier")):
        return "Noto Sans Mono"
    if any(word in name for word in ("serif", "times", "roman", "book")) and "sans" not in name:
        return "Noto Serif"
    return "Noto Sans"


def font_rows(families, index: dict[str, list[FontInfo]]) -> list[dict]:
    """One row per family name (every installed font Qt lists), sorted by name."""
    return [family_status(family, index) for family in sorted(set(families), key=str.casefold)]


def families_in(value) -> set[str]:
    """Every "font_family" named anywhere inside a payload (a caption or title preset, a composition)."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "font_family" and isinstance(item, str) and item.strip():
                found.add(item.strip())
            else:
                found |= families_in(item)
    elif isinstance(value, list):
        for item in value:
            found |= families_in(item)
    return found


__all__ = ["ALTERNATIVES", "EMBEDDING_WORDS", "FontInfo", "OPEN_LICENCES", "alternative", "embedding",
           "families_in", "family_status", "font_folders", "font_rows", "installed_fonts", "open_licence",
           "read_font", "read_font_bytes", "status"]
