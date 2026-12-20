"""The Style Library: styles for "stories" (decision 84, docs/research/nafay3d-study.md).

A story is one HTML page that draws every frame of an animation on a canvas from the time alone (story_render.py
renders it). A style is a folder with:
  style-card.json         the look, how it explains, fonts, sizes for phones, the sound rules ("sheet", "sound")
  reference-source.html   a complete working story page in that style (the worked example)
  prompt-*.txt            the saved prompts (topic / voiceover x build directly / storyboard first, clone)
  poster.jpg, preview.mp4 what it looks like
The owner's copy of the Nafay 3D Style Library (62 styles) is read from HIS folder at run time and never copied into
Cutroom (no licence was given for its code); Cutroom's own styles live in resources/story_styles in the same layout.

  library_folder(settings, environ)   his library folder: the "style_library_folder" setting, the environment, then
                                      the default folder when it exists
  library_folders(...)                his folder and Cutroom's own styles folder (those that exist)
  load_styles(folder)                 the StyleCards of a folder (or of every library folder); a bad card is skipped
                                      with a log line
  find_style(id_or_name)              one style by id ("punch-captions"), folder ("48-punch-captions"), number ("48")
                                      or name ("Punch Captions")
  menu_lines(styles)                  one plain line per style, for Claude's menu
  reference_text(card), prompt_text(card, variant)   the saved files, read when asked

Offline assets: the reference pages load Google Fonts (OFL) and Three.js r128 (MIT) from the internet. The renderer
never touches the network: fetch_assets() downloads them ONCE (only when the owner allows it) into
<data dir>/story_assets with their licence files and a manifest of SHA-256 sums, and story_render serves them to the
page in place of the internet addresses (font_css, asset_routes). Cutroom's own fonts (BUNDLED_FONTS: Noto Nastaliq
Urdu for Urdu words) need no download: use_bundled_font() puts the copy shipped in resources/fonts there in the same
way, with its licence.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import threading
import urllib.parse

_LOG = logging.getLogger("cutroom")

ROOT = Path(__file__).resolve().parent
OWN_STYLES = ROOT / "resources" / "story_styles"
DEFAULT_LIBRARY = Path(r"D:\projects\Cutroom-Research\nafay3d-2026-11-21\style-library-prompts")
SETTING = "style_library_folder"
SETTINGS_FILE = "story_settings.json"
ENV_LIBRARY = "CUTROOM_STYLE_LIBRARY"
CARD_FILE = "style-card.json"
REFERENCE_FILE = "reference-source.html"
DEFAULT_SIZE = (1280, 720)
ASSETS_FOLDER = "story_assets"
MANIFEST = "manifest.json"
ORIGIN = "http://cutroom.story/"   # The address story_render serves the page and its local files from.

# The saved prompt of each variant: (his words as a topic / his own voiceover) x (build at once / storyboard first).
PROMPT_VARIANTS = {
    "topic": "prompt-topic-build-directly.txt",
    "topic-storyboard": "prompt-topic-storyboard-first.txt",
    "voiceover": "prompt-voiceover-build-directly.txt",
    "voiceover-storyboard": "prompt-voiceover-storyboard-first.txt",
    "clone": "prompt-clone-from-screenshot.txt",
}

THREE_VERSION = "r128"
THREE_URL = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"
THREE_LICENCE_URL = "https://raw.githubusercontent.com/mrdoob/three.js/r128/LICENSE"
THREE_ROUTE = "three.js/r128/three.min.js"   # Any address ending so is served from the local copy.
GOOGLE_CSS = "https://fonts.googleapis.com/css2"
FONT_LICENCE_URLS = ("https://raw.githubusercontent.com/google/fonts/main/ofl/{slug}/OFL.txt",
                     "https://raw.githubusercontent.com/google/fonts/main/apache/{slug}/LICENSE.txt",
                     "https://raw.githubusercontent.com/google/fonts/main/ufl/{slug}/UFL.txt")
FONT_METADATA_URL = "https://raw.githubusercontent.com/google/fonts/main/ofl/{slug}/METADATA.pb"
# A plain program name: Google then sends one TrueType file per style and weight (every character, no subsets).
USER_AGENT = "CutroomLocal/1.0 (offline video editor; story fonts)"
MAX_DOWNLOAD = 20 * 1024 * 1024

_FOOTAGE_WORDS = re.compile(r"\b(A-roll|your own footage|my own footage|your footage|your clip|talking-head clip)\b",
                            re.I)
_FONT_URL = re.compile(r"https://fonts\.googleapis\.com/css2?\?[^\"'\s<>`)]+")


class StyleError(ValueError):
    """A style card or a prompt that cannot be used; the message is plain English for the owner."""


@dataclass
class StyleCard:
    id: str
    num: str
    name: str
    family: str
    width: int
    height: int
    footage: bool          # Drawn over the owner's own video (his clip is fed to the page)
    three: bool            # Uses Three.js (3D)
    look: str
    how: str
    fonts: str
    sizes: str
    sheet: list = field(default_factory=list)
    sound: list = field(default_factory=list)
    folder: Path | None = None
    demo: str = ""
    replace: str = ""
    keep: str = ""
    vo_line: str = ""
    full_mix: str = ""
    vo_mix: str = ""

    @property
    def tall(self) -> bool:
        return self.height > self.width

    @property
    def key(self) -> str:
        """The folder name ("48-punch-captions"), else the id."""
        return self.folder.name if self.folder is not None else self.id


# ----------------------------------------------------------------------------------------------- the folders
_DATA = {"dir": None}


def configure(data_dir) -> None:
    """The data folder (its story_settings.json and story_assets); the window sets it at start."""
    _DATA["dir"] = Path(data_dir) if data_dir is not None else None


def data_dir() -> Path | None:
    """configure()'s folder, else the engines' window folder, else CUTROOM_DATA_DIR; None when none is known."""
    if _DATA["dir"] is not None:
        return Path(_DATA["dir"])
    try:
        import engines
        if engines.WINDOW.get("data_dir"):
            return Path(engines.WINDOW["data_dir"])
    except ImportError:  # pragma: no cover - engines ships with Cutroom
        pass
    configured = os.environ.get("CUTROOM_DATA_DIR")
    return Path(configured) if configured else None


def load_settings(folder=None) -> dict:
    """{"style_library_folder": ...} from <data>/story_settings.json (empty when missing or damaged)."""
    folder = Path(folder) if folder is not None else data_dir()
    if folder is None:
        return {}
    try:
        data = json.loads((folder / SETTINGS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(values: dict, folder=None) -> Path:
    folder = Path(folder) if folder is not None else data_dir()
    if folder is None:
        raise StyleError("Cutroom does not know its data folder yet, so the setting cannot be saved.")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / SETTINGS_FILE
    merged = {**load_settings(folder), **dict(values)}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temporary, path)
    return path


def _setting(settings, key: str):
    if settings is None:
        return None
    if isinstance(settings, dict):
        return settings.get(key)
    return getattr(settings, key, None)


def library_folder(settings=None, environ=None) -> Path | None:
    """The owner's Style Library folder: the "style_library_folder" setting (``settings``: a mapping or an object;
    None reads <data>/story_settings.json), then CUTROOM_STYLE_LIBRARY, then DEFAULT_LIBRARY; only one that exists."""
    environ = os.environ if environ is None else environ
    if settings is None:
        settings = load_settings()
    for value in (_setting(settings, SETTING), environ.get(ENV_LIBRARY), str(DEFAULT_LIBRARY)):
        if value and Path(str(value)).expanduser().is_dir():
            return Path(str(value)).expanduser()
    return None


def library_folders(settings=None, environ=None) -> list[Path]:
    """His library folder (when found) and Cutroom's own styles folder (when it has styles)."""
    found = [folder for folder in (library_folder(settings, environ), OWN_STYLES)
             if folder is not None and folder.is_dir()]
    unique, seen = [], set()
    for folder in found:
        key = os.path.normcase(str(folder.resolve()))
        if key not in seen:
            seen.add(key)
            unique.append(folder)
    return unique


# ----------------------------------------------------------------------------------------------- the cards
def _text(value) -> str:
    return " ".join(str(value).split()) if isinstance(value, (str, int, float)) else ""


def _lines(value) -> list:
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    return [str(item).strip() for item in value if str(item).strip()] if isinstance(value, list) else []


def _size(value) -> tuple[int, int]:
    found = re.fullmatch(r"\s*(\d{2,5})\s*[xX]\s*(\d{2,5})\s*", str(value or ""))
    return (int(found.group(1)), int(found.group(2))) if found else DEFAULT_SIZE


def load_card(folder) -> StyleCard:
    """The StyleCard of one style folder; StyleError when its card is missing or unusable."""
    folder = Path(folder)
    try:
        data = json.loads((folder / CARD_FILE).read_text(encoding="utf-8"))
    except OSError as error:
        raise StyleError(f"{folder.name}: no style card ({error.strerror or error}).") from error
    except ValueError as error:
        raise StyleError(f"{folder.name}: the style card is not valid JSON ({error}).") from error
    if not isinstance(data, dict):
        raise StyleError(f"{folder.name}: the style card is not a JSON object.")
    style_id, name = _text(data.get("id")), _text(data.get("name"))
    if not style_id or not name:
        raise StyleError(f"{folder.name}: the style card has no id or name.")
    if not (folder / REFERENCE_FILE).is_file():
        raise StyleError(f"{folder.name}: the reference page {REFERENCE_FILE} is missing.")
    width, height = _size(data.get("canvas"))
    sheet = _lines(data.get("sheet"))
    look = _text(data.get("look"))
    footage = bool(data.get("footage")) or bool(_FOOTAGE_WORDS.search(" ".join([look, *sheet])))
    return StyleCard(id=style_id, num=_text(data.get("num")), name=name, family=_text(data.get("family")),
                     width=width, height=height, footage=footage, three=bool(data.get("three")), look=look,
                     how=_text(data.get("how")), fonts=_text(data.get("fonts")), sizes=_text(data.get("sizes")),
                     sheet=sheet, sound=_lines(data.get("sound")), folder=folder, demo=_text(data.get("demo")),
                     replace=_text(data.get("replace")), keep=_text(data.get("keep")),
                     vo_line=_text(data.get("voLine")), full_mix=_text(data.get("full")),
                     vo_mix=_text(data.get("voMix")))


def load_styles(folder=None) -> list[StyleCard]:
    """Every style in ``folder`` (each sub-folder with a style card), sorted by number then name; None = every
    library folder. A bad card is skipped with a log line, never an error."""
    folders = [Path(folder)] if folder is not None else library_folders()
    styles: list[StyleCard] = []
    for root in folders:
        try:
            children = sorted(item for item in root.iterdir() if item.is_dir())
        except OSError as error:
            _LOG.warning("Style Library: %s cannot be read (%s).", root, error)
            continue
        for child in children:
            if not (child / CARD_FILE).exists():
                continue
            try:
                styles.append(load_card(child))
            except StyleError as error:
                _LOG.warning("Style Library: skipped %s", error)
    return sorted(styles, key=lambda card: (int(card.num) if card.num.isdigit() else 9999, card.name.lower()))


def _plain(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text).lower())


def find_style(id_or_name: str, styles=None) -> StyleCard | None:
    """One style by its id, folder name, number or name (spaces, case and dashes do not matter)."""
    styles = load_styles() if styles is None else styles
    wanted = _plain(id_or_name)
    if not wanted:
        return None
    for card in styles:
        names = {_plain(card.id), _plain(card.name), _plain(card.key)}
        if wanted in names or (card.num and wanted in {card.num, card.num.lstrip("0")}):
            return card
    return None


def _first_sentence(text: str, limit: int = 160) -> str:
    sentence = re.split(r"(?<=[.!?])\s", text.strip(), maxsplit=1)[0] if text else ""
    sentence = sentence.split(":")[0] if len(sentence) > limit else sentence
    return sentence if len(sentence) <= limit else sentence[:limit - 3].rsplit(" ", 1)[0] + "..."


def menu_lines(styles) -> list[str]:
    """One plain line per style for Claude: id, family, size, footage or not, the look in one sentence."""
    lines = []
    for card in styles:
        shape = f"{card.width}x{card.height} {'tall' if card.tall else 'wide'}"
        over = "over his footage" if card.footage else "full-screen graphics"
        extra = ", 3D" if card.three else ""
        lines.append(f"{card.key} | {card.name} | {card.family or 'Style'} | {shape} | {over}{extra} | "
                     f"{_first_sentence(card.look)}")
    return lines


# ----------------------------------------------------------------------------------------------- the panel's helpers
POSTER_FILE = "poster.jpg"
PREVIEW_FILE = "preview.mp4"


def poster_path(card: StyleCard) -> Path | None:
    """The style's poster picture (poster.jpg in its folder), None when it has none."""
    path = card.folder / POSTER_FILE if card.folder is not None else None
    return path if path is not None and path.is_file() else None


def preview_path(card: StyleCard) -> Path | None:
    """The style's moving preview (preview.mp4 in its folder), None when it has none."""
    path = card.folder / PREVIEW_FILE if card.folder is not None else None
    return path if path is not None and path.is_file() else None


# "Use for the next edit" (the Style Library panel): the style the next Vidu edit's design must use, for this
# session. edit_design.story_menu then offers only this style, and the design that names it takes it (used_next_style).
_NEXT = {"style": "", "storyboard": False}


def set_next_style(key: str, *, storyboard: bool = False) -> None:
    """The style (its key, "06-warm-canvas") the next edit's story must use; "" clears it. ``storyboard``: that
    story starts with Claude's storyboard (shown, never waited for)."""
    _NEXT["style"] = str(key or "").strip()
    _NEXT["storyboard"] = bool(storyboard) and bool(_NEXT["style"])


def next_style() -> str:
    return _NEXT["style"]


def next_storyboard() -> bool:
    return bool(_NEXT["storyboard"])


def used_next_style(key: str) -> bool:
    """A design named ``key``: when it is the chosen next style, the choice is used up (cleared). True when it was."""
    if _NEXT["style"] and _NEXT["style"] == str(key or "").strip():
        set_next_style("")
        return True
    return False


# ----------------------------------------------------------------------------------------------- the saved files
def reference_path(card: StyleCard) -> Path:
    if card.folder is None:
        raise StyleError(f"The style {card.name} has no folder.")
    return card.folder / REFERENCE_FILE


def reference_text(card: StyleCard) -> str:
    """The style's reference page (a complete working story), read now from its folder."""
    try:
        return reference_path(card).read_text(encoding="utf-8")
    except OSError as error:
        raise StyleError(f"The reference page of {card.name} cannot be read ({error}).") from error


def prompt_text(card: StyleCard, variant: str = "voiceover") -> str:
    """The style's saved prompt of one variant (PROMPT_VARIANTS: topic, topic-storyboard, voiceover,
    voiceover-storyboard, clone), read now from its folder."""
    name = PROMPT_VARIANTS.get(str(variant).strip().lower())
    if name is None:
        raise StyleError(f"There is no prompt called {variant!r}. Use one of: {', '.join(PROMPT_VARIANTS)}.")
    if card.folder is None:
        raise StyleError(f"The style {card.name} has no folder.")
    try:
        return (card.folder / name).read_text(encoding="utf-8")
    except OSError as error:
        raise StyleError(f"The {variant} prompt of {card.name} cannot be read ({error}).") from error


# ----------------------------------------------------------------------------------------------- offline assets
def font_requests(html: str) -> dict:
    """{family: {(italic 0/1, weight), ...}} of every Google Fonts address in a page."""
    wanted: dict[str, set] = {}
    for url in _FONT_URL.findall(html or ""):
        query = urllib.parse.urlsplit(url.replace("&amp;", "&")).query
        for value in urllib.parse.parse_qs(query).get("family", []):
            family, _, spec = value.partition(":")
            family = family.replace("+", " ").strip()
            if not family:
                continue
            wanted.setdefault(family, set()).update(_axis_pairs(spec))
    return wanted


def _axis_pairs(spec: str) -> set:
    """"wght@400;700" -> {(0, 400), (0, 700)}; "ital@0;1" -> {(0, 400), (1, 400)}; "ital,wght@0,400;1,700"."""
    axes, _, values = spec.partition("@")
    if not values:
        return {(0, 400)}
    names = [name.strip() for name in axes.split(",")]
    pairs = set()
    for item in values.split(";"):
        parts = item.split(",")
        if len(parts) != len(names):
            continue
        axis = dict(zip(names, parts))
        try:
            italic = int(axis.get("ital", "0"))
            weight = axis.get("wght", "400")
            weight = int(float(weight.split("..")[0]))
        except ValueError:
            continue
        pairs.add((italic, weight))
    return pairs or {(0, 400)}


def fonts_for(card_or_html) -> list[str]:
    """The font families a style's reference page (or any page text) loads from Google Fonts."""
    html = reference_text(card_or_html) if isinstance(card_or_html, StyleCard) else str(card_or_html or "")
    return sorted(font_requests(html))


def font_query(family: str, pairs) -> str:
    """The css2 address for one family with its styles: Google wants the pairs sorted."""
    return font_queries(family, pairs)[0]


def font_queries(family: str, pairs) -> list[str]:
    """The css2 addresses to try for one family, best first: every style and weight asked for, then only the
    italics (a family with one weight refuses a weight list), then the plain family."""
    pairs = sorted(set(pairs) or {(0, 400)})
    name = family.replace(" ", "+")
    plain = f"{GOOGLE_CSS}?family={name}&display=block"
    italics = sorted({italic for italic, _ in pairs})
    queries = []
    if pairs != [(0, 400)]:
        if italics == [0]:
            queries.append(f"{GOOGLE_CSS}?family={name}:wght@{';'.join(str(w) for _, w in pairs)}&display=block")
        else:
            queries.append(f"{GOOGLE_CSS}?family={name}:ital,wght@{';'.join(f'{i},{w}' for i, w in pairs)}"
                           "&display=block")
            queries.append(f"{GOOGLE_CSS}?family={name}:ital@{';'.join(str(i) for i in italics)}&display=block")
    queries.append(plain)
    return list(dict.fromkeys(queries))


def font_slug(family: str) -> str:
    return re.sub(r"[^a-z0-9]", "", family.lower())


def assets_dir(folder=None) -> Path | None:
    """<data dir>/story_assets (None when the data folder is not known)."""
    folder = Path(folder) if folder is not None else data_dir()
    return folder / ASSETS_FOLDER if folder is not None else None


def load_manifest(assets=None) -> dict:
    assets = Path(assets) if assets is not None else assets_dir()
    if assets is None:
        return {}
    try:
        data = json.loads((assets / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _default_fetch(url: str, headers: dict | None = None) -> bytes:
    """One download (only called by fetch_assets, which the owner allowed)."""
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=60) as answer:  # noqa: S310 - fixed https addresses only
        data = answer.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise StyleError(f"{url} is larger than Cutroom takes.")
    return data


_FACE = re.compile(r"@font-face\s*\{(.*?)\}", re.S)


def _faces(css: str) -> list[dict]:
    faces = []
    for body in _FACE.findall(css):
        family = re.search(r"font-family:\s*['\"]?([^;'\"]+)", body)
        style = re.search(r"font-style:\s*(\w+)", body)
        weight = re.search(r"font-weight:\s*([\d ]+)", body)
        src = re.search(r"url\(([^)]+)\)", body)
        if family and src:
            faces.append({"family": family.group(1).strip(), "style": style.group(1) if style else "normal",
                          "weight": weight.group(1).strip() if weight else "400",
                          "url": src.group(1).strip("'\"")})
    return faces


def wanted_fonts(folders=None) -> dict:
    """{family: pairs} over every reference page of the library folders (or the given style folders)."""
    wanted: dict[str, set] = {}
    for card in load_styles() if folders is None else [card for f in folders for card in load_styles(f)]:
        try:
            html = reference_text(card)
        except StyleError:
            continue
        for family, pairs in font_requests(html).items():
            wanted.setdefault(family, set()).update(pairs)
    return wanted


def fetch_assets(folder=None, *, fonts: dict | None = None, three: bool = True, fetch=None, progress=None) -> dict:
    """Download the story fonts (Google Fonts, OFL) and Three.js r128 (MIT) with their licence files into
    <data dir>/story_assets, once; files already there with the right checksum are kept. NETWORK: call it only
    when the owner allows downloads. ``fonts`` = {family: {(italic, weight)}} (default: every family the library's
    reference pages load); ``fetch(url, headers) -> bytes`` replaces the download (tests). Returns the manifest
    (also written to story_assets/manifest.json) plus "problems": plain lines for what could not be fetched."""
    assets = assets_dir(folder)
    if assets is None:
        raise StyleError("Cutroom does not know its data folder yet, so the story assets have no place.")
    fetch = fetch or _default_fetch
    fonts = wanted_fonts() if fonts is None else {name: set(pairs) for name, pairs in fonts.items()}
    (assets / "fonts").mkdir(parents=True, exist_ok=True)
    (assets / "licences").mkdir(parents=True, exist_ok=True)
    manifest = load_manifest(assets)
    manifest.setdefault("fonts", {})
    problems: list[str] = []
    steps = len(fonts) + (1 if three else 0)

    def note(done: int, text: str) -> None:
        if progress:
            progress(done / max(1, steps), text)

    for number, family in enumerate(sorted(fonts)):
        note(number, f"Font {family}")
        try:
            manifest["fonts"][family] = _fetch_family(assets, family, fonts[family], fetch,
                                                      manifest["fonts"].get(family))
        except Exception as error:  # noqa: BLE001 - one family failing never stops the others
            problems.append(f"The font {family} could not be downloaded ({error}).")
    if three:
        note(len(fonts), "Three.js")
        try:
            manifest["three"] = _fetch_three(assets, fetch, manifest.get("three"))
        except Exception as error:  # noqa: BLE001
            problems.append(f"Three.js could not be downloaded ({error}).")
    manifest["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    (assets / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    note(steps, "Done")
    return {**manifest, "problems": problems}


def _kept(path: Path, sha: str) -> bool:
    try:
        return path.is_file() and _sha256(path.read_bytes()) == sha
    except OSError:
        return False


def _fetch_family(assets: Path, family: str, pairs, fetch, before) -> dict:
    queries = font_queries(family, pairs)
    if before and before.get("query") in queries and all(_kept(assets / "fonts" / face["file"], face["sha256"])
                                                         for face in before.get("faces", [])):
        return before
    faces, query, last_error = [], "", None
    for query in queries:
        try:
            faces = _faces(fetch(query, {"User-Agent": USER_AGENT}).decode("utf-8", errors="replace"))
        except Exception as error:  # noqa: BLE001 - try the simpler address
            last_error = error
            continue
        if faces:
            break
    if not faces:
        raise StyleError(f"Google Fonts sent no font files ({last_error or 'empty answer'})")
    files: dict[str, dict] = {}
    entries = []
    for face in faces:
        url = face["url"]
        if url not in files:
            data = fetch(url, {"User-Agent": USER_AGENT})
            extension = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower() or ".ttf"
            name = f"{font_slug(family)}-{_sha256(url.encode())[:10]}{extension}"
            (assets / "fonts" / name).write_bytes(data)
            files[url] = {"file": name, "sha256": _sha256(data), "bytes": len(data)}
        entries.append({"style": face["style"], "weight": face["weight"], "source": url, **files[url]})
    licence = None
    for pattern in FONT_LICENCE_URLS:
        try:
            text = fetch(pattern.format(slug=font_slug(family)), {})
        except Exception:  # noqa: BLE001 - try the next licence folder
            continue
        licence = {"file": f"{font_slug(family)}-{Path(pattern).name}", "source": pattern.format(
            slug=font_slug(family)), "sha256": _sha256(text),
            "licence": {"OFL.txt": "OFL-1.1", "LICENSE.txt": "Apache-2.0", "UFL.txt": "UFL-1.0"}[Path(pattern).name]}
        (assets / "licences" / licence["file"]).write_bytes(text)
        break
    if licence is None:  # A few families keep only their METADATA.pb, which names the licence.
        source = FONT_METADATA_URL.format(slug=font_slug(family))
        try:
            text = fetch(source, {})
        except Exception:  # noqa: BLE001
            text = b""
        if b'license: "OFL"' in text:
            licence = {"file": f"{font_slug(family)}-METADATA.pb", "source": source, "sha256": _sha256(text),
                       "licence": "OFL-1.1"}
            (assets / "licences" / licence["file"]).write_bytes(text)
    if licence is None:
        raise StyleError("its licence file could not be found, so it is not kept")
    return {"query": query, "faces": entries, "licence": licence}


def _fetch_three(assets: Path, fetch, before) -> dict:
    target = assets / "three" / "three.min.js"
    if before and _kept(target, before.get("sha256", "")) and (assets / "licences" / "three-LICENSE.txt").is_file():
        return before
    data = fetch(THREE_URL, {})
    if b"three" not in data[:2000].lower():
        raise StyleError("the file is not Three.js")
    licence = fetch(THREE_LICENCE_URL, {})
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    (assets / "licences" / "three-LICENSE.txt").write_bytes(licence)
    return {"version": THREE_VERSION, "file": "three/three.min.js", "source": THREE_URL, "sha256": _sha256(data),
            "bytes": len(data), "licence": {"file": "three-LICENSE.txt", "source": THREE_LICENCE_URL,
                                            "sha256": _sha256(licence), "licence": "MIT"}}


# Cutroom's own fonts (resources/fonts, OFL, shipped with Cutroom): {family: (the font file, its licence file, the
# weights it has)}. use_bundled_font puts one into the story assets like a downloaded font, so the renderer serves it
# the same way (font_css) - no download, and no copy of the font inside the page.
FONTS_DIR = ROOT / "resources" / "fonts"
BUNDLED_FONTS = {"Noto Nastaliq Urdu": ("NotoNastaliqUrdu/NotoNastaliqUrdu[wght].ttf", "NotoNastaliqUrdu/OFL.txt",
                                        "400 700")}
_MANIFEST_LOCK = threading.Lock()


def use_bundled_font(family: str, assets=None) -> bool:
    """Cutroom's own copy of ``family`` (BUNDLED_FONTS) in the story assets with its licence and a manifest entry,
    so font_css serves it to every page from ORIGIN/assets/fonts/ (the page names the family in a Google Fonts
    address or in its CSS). A copy already there with the right checksum, or the family already downloaded, is
    kept. True when the family is served now; False when it is not bundled, the data folder is not known or the
    files cannot be copied."""
    entry = BUNDLED_FONTS.get(family)
    assets = Path(assets) if assets is not None else assets_dir()
    if entry is None or assets is None:
        return False
    font_file, licence_file, weight = entry
    try:
        data = (FONTS_DIR / font_file).read_bytes()
        licence = (FONTS_DIR / licence_file).read_bytes()
    except OSError:
        return False
    sha = _sha256(data)
    with _MANIFEST_LOCK:
        manifest = load_manifest(assets)
        before = manifest.get("fonts", {}).get(family)
        if before and before.get("faces") and all(_kept(assets / "fonts" / face.get("file", ""),
                                                        face.get("sha256", "")) for face in before["faces"]) \
                and (not before.get("bundled") or before["faces"][0].get("sha256") == sha):
            return True
        name = f"{font_slug(family)}-cutroom{Path(font_file).suffix.lower()}"
        licence_name = f"{font_slug(family)}-{Path(licence_file).name}"
        try:
            (assets / "fonts").mkdir(parents=True, exist_ok=True)
            (assets / "licences").mkdir(parents=True, exist_ok=True)
            (assets / "fonts" / name).write_bytes(data)
            (assets / "licences" / licence_name).write_bytes(licence)
            manifest.setdefault("fonts", {})[family] = {
                "query": "", "bundled": True,
                "faces": [{"style": "normal", "weight": weight, "source": f"resources/fonts/{font_file}",
                           "file": name, "sha256": sha, "bytes": len(data)}],
                "licence": {"file": licence_name, "source": f"resources/fonts/{licence_file}",
                            "sha256": _sha256(licence), "licence": "OFL-1.1"}}
            manifest["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
            fresh = assets / f"{MANIFEST}.new"
            fresh.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(fresh, assets / MANIFEST)
        except OSError as error:
            _LOG.warning("The font %s could not be put into the story assets: %s", family, error)
            return False
    return True


def font_css(assets=None) -> dict:
    """{family: CSS text} with an @font-face for every cached file, served from ORIGIN/assets/fonts/."""
    assets = Path(assets) if assets is not None else assets_dir()
    css = {}
    for family, record in load_manifest(assets).get("fonts", {}).items():
        rules = []
        for face in record.get("faces", []):
            if not (assets / "fonts" / face["file"]).is_file():
                continue
            kind = {".woff2": "woff2", ".woff": "woff", ".otf": "opentype"}.get(Path(face["file"]).suffix, "truetype")
            rules.append(f"@font-face {{ font-family: '{family}'; font-style: {face['style']}; font-weight: "
                         f"{face['weight']}; font-display: block; src: url({ORIGIN}assets/fonts/{face['file']}) "
                         f"format('{kind}'); }}")
        if rules:
            css[family] = "\n".join(rules)
    return css


def asset_routes(assets=None) -> dict:
    """{address ending: local file} for the other cached files (Three.js r128)."""
    assets = Path(assets) if assets is not None else assets_dir()
    three = load_manifest(assets).get("three") if assets is not None else None
    if three and (assets / three["file"]).is_file():
        return {THREE_ROUTE: str(assets / three["file"])}
    return {}


def rewrite_list(html: str, assets=None) -> list[tuple[str, str]]:
    """(internet address in the page, what the renderer serves instead) for every Google Fonts and cdnjs address
    a page loads: "local fonts: <families>" / "local Three.js r128", or "MISSING: ..." when it is not cached (the
    page then falls back to its own fonts, and a 3D page has no Three.js)."""
    assets = Path(assets) if assets is not None else assets_dir()
    cached = font_css(assets) if assets is not None else {}
    routes = asset_routes(assets) if assets is not None else {}
    rows = []
    for url in dict.fromkeys(_FONT_URL.findall(html or "")):
        families = sorted(font_requests(url))
        missing = [name for name in families if name not in cached]
        rows.append((url, f"MISSING: {', '.join(missing)}" if missing else f"local fonts: {', '.join(families)}"))
    for url in dict.fromkeys(re.findall(r"https://cdnjs\.cloudflare\.com/[^\"'\s<>]+", html or "")):
        local = next((f for ending, f in routes.items() if url.endswith(ending)), None)
        rows.append((url, f"local Three.js {THREE_VERSION}" if local else "MISSING: Three.js r128"))
    return rows
