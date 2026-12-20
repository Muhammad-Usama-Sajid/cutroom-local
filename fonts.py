"""The fonts that come with Cutroom (the owner's decisions 43 and 51 of 14 November 2026).

Ten free (SIL Open Font License) families ship in resources/fonts/<folder>/, each with its OFL.txt; the README there
lists every file's source, version and SHA-256:

  Noto Nastaliq Urdu   the default Urdu font (URDU_FONT)
  Gulzar               a second Nastaliq
  Noto Naskh Arabic    Arabic (ARABIC_FONT)
  Amiri                Arabic, a classic Naskh book face
  Noto Sans            English
  Amiri Quran          Quran verse captions (QURAN_FONT): made for Quran text with all its marks. The verse WORDS
                       stay the verified Uthmani text of quran_text.py; only the font is chosen here. (KFGQPC
                       Uthmanic Script HAFS was checked and left out: its licence says it "may not be reproduced,
                       modified without the express written approval" of the King Fahd Complex.)
  Anton, Mr Dafoe,     the "Clean Cards" motion look's headline, handwritten accent word and wide section words
  Krona One            (motion_look.py; added 15 November 2026)
  Instrument Serif     the italic serif for ONE key word of a caption (captions.emphasise font "serif"; its italic
                       file only, Latin only; added 16 November 2026, SERIF_ACCENT_FONT)
  Montserrat           the heavy, clean English caption font (its variable-weight file; added 2 December 2026,
                       CAPTION_FONT)

``register()`` adds them to Qt's font list for this run (once; nothing is installed in Windows). The window
(main.py), the Self-Test (self_test._load_fonts) and the thumbnail composer call it; graphics_renderer calls
``ensure(family)`` before it lays out a text in one of these families, so every path that draws text - the window,
the command line, MCP, exports in a worker - finds them. FFmpeg never draws Cutroom's text (no drawtext), so no
font file path is passed to it.

``default_family(family, text)``: where Cutroom picks a font by itself, Urdu words get Noto Nastaliq Urdu - but
only while the font is still the stock one (STOCK_FAMILY, effects.Graphic's default and an untouched Brand Kit's);
a font the owner or his Brand Kit chose always wins. Used by captions from a transcript or a sidecar
(motion_templates.insert_captions), translated captions (caption_translate) and the Kanzul Iman line of Quran
captions (quran_captions, whose verse line takes ``quran_family()``). Maps (maps.py) and the thumbnail composer
(thumbnail_composer.URDU_FONTS) name Noto Nastaliq Urdu for Urdu themselves.

The frozen app carries the folder (build_installer.py bundles the whole resources folder).
"""

from __future__ import annotations

from pathlib import Path
import re
import sys
import threading

FONTS_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources" / "fonts"
URDU_FONT = "Noto Nastaliq Urdu"
NASTALIQ_FONT = "Gulzar"
ARABIC_FONT = "Noto Naskh Arabic"
NASKH_FONT = "Amiri"
ENGLISH_FONT = "Noto Sans"
QURAN_FONT = "Amiri Quran"
STOCK_FAMILY = "Segoe UI"   # effects.Graphic's font and brand_kit.new_kit's: nobody chose it.
SERIF_ACCENT_FONT = "Instrument Serif"   # Its italic file only: a key word in a second font (Latin only).
CAPTION_FONT = "Montserrat"   # The heavy, clean English caption font of the trending Shorts look (2 Dec 2026).
FONT_SUFFIXES = (".ttf", ".otf")
# family -> its folder under resources/fonts
BUNDLED = {URDU_FONT: "NotoNastaliqUrdu", NASTALIQ_FONT: "Gulzar", ARABIC_FONT: "NotoNaskhArabic",
           NASKH_FONT: "Amiri", ENGLISH_FONT: "NotoSans", QURAN_FONT: "AmiriQuran",
           # The "Clean Cards" motion look's fonts (motion_look.py; OWNER_REQUESTS 102, 15 November 2026).
           "Anton": "Anton", "Mr Dafoe": "MrDafoe", "Krona One": "KronaOne",
           # The italic serif for one key word of a caption (captions.emphasise font; 16 November 2026).
           SERIF_ACCENT_FONT: "InstrumentSerif",
           # The English caption font (one variable-weight file; the owner's 4/10 of 2 December 2026).
           CAPTION_FONT: "Montserrat"}
# Letters Urdu uses and Arabic does not (Urdu also writes these Persian ones); one of them marks a text as Urdu.
URDU_LETTERS = frozenset("ٹڈڑںےۓھہۃیکگپچژ")
_ARABIC_SCRIPT = re.compile("[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_LATIN = re.compile(r"[A-Za-z]")

_REGISTERED: dict[str, int] = {}   # font file -> Qt's id (-1: Qt could not read it)
_ENSURED: set[str] = set()         # bundled families Qt was seen to have (ensure)
_LOCK = threading.Lock()


def font_files(folder: Path | None = None, family: str | None = None) -> list[Path]:
    """The bundled font files (every family, or ``family``'s), sorted."""
    root = Path(folder) if folder is not None else FONTS_DIR
    folders = [BUNDLED[family]] if family in BUNDLED else ([] if family else list(BUNDLED.values()))
    found = []
    for name in folders:
        place = root / name
        if place.is_dir():
            found.extend(sorted(path for path in place.iterdir() if path.suffix.lower() in FONT_SUFFIXES))
    return found


def bundled_folders(folder: Path | None = None) -> list[Path]:
    """The family folders that exist (font_licences can read their licences from them)."""
    root = Path(folder) if folder is not None else FONTS_DIR
    return [root / name for name in BUNDLED.values() if (root / name).is_dir()]


def _qt_ready() -> bool:
    try:
        from PySide6.QtGui import QGuiApplication
    except ImportError:
        return False
    return QGuiApplication.instance() is not None


def register(folder: Path | None = None) -> list[str]:
    """Add every bundled font to Qt's list for this run (each file once). Returns the families Qt now has from
    them; [] before a Qt application exists (nothing to add them to)."""
    if not _qt_ready():
        return []
    from PySide6.QtGui import QFont, QFontDatabase
    families: list[str] = []
    with _LOCK:  # Render workers may ask at the same time (QFontDatabase itself is thread-safe).
        if not QFont.substitutes(STOCK_FAMILY):
            # Where Segoe UI is missing (Qt's offscreen platform lists no Windows fonts) its words are drawn in
            # Noto Sans, the free font closest to it (font_licences.ALTERNATIVES), not in whichever font Qt finds.
            QFont.insertSubstitution(STOCK_FAMILY, ENGLISH_FONT)
        for path in font_files(folder):
            key = str(path.resolve())
            if key not in _REGISTERED:
                _REGISTERED[key] = QFontDatabase.addApplicationFont(key)
            ident = _REGISTERED[key]
            if ident >= 0:
                families.extend(name for name in QFontDatabase.applicationFontFamilies(ident)
                                if name not in families)
    return families


def state() -> tuple:
    """What ``register`` has changed so far (tests put it back with ``restore``: the leak guard counts Qt's fonts)."""
    from PySide6.QtGui import QFont
    with _LOCK:
        return dict(_REGISTERED), set(_ENSURED), tuple(QFont.substitutes(STOCK_FAMILY))


def restore(saved: tuple) -> None:
    """Take away the fonts registered after ``state()`` was taken (and the Segoe UI stand-in, if it was new)."""
    from PySide6.QtGui import QFont, QFontDatabase
    registered, ensured, substitutes = saved
    with _LOCK:
        for key, ident in list(_REGISTERED.items()):
            if key not in registered and ident >= 0:
                QFontDatabase.removeApplicationFont(ident)
        _REGISTERED.clear()
        _REGISTERED.update(registered)
        _ENSURED.clear()
        _ENSURED.update(ensured)
        if not substitutes:
            QFont.removeSubstitutions(STOCK_FAMILY)


def ensure(family: str) -> bool:
    """Before drawing text in ``family``: one of Cutroom's families that Qt does not list yet is registered. Only a
    dictionary look-up after the first time (graphics_renderer calls it for every text). Returns whether
    ``family`` is one of Cutroom's and Qt has it."""
    if family not in BUNDLED:
        return False
    if family in _ENSURED:
        return True
    if not _qt_ready():
        return False
    from PySide6.QtGui import QFontDatabase
    if not QFontDatabase.hasFamily(family):
        register()
    if QFontDatabase.hasFamily(family):
        _ENSURED.add(family)
        return True
    return False


def is_bundled(family: str) -> bool:
    """Whether ``family`` ships with Cutroom and its file is here."""
    return bool(font_files(family=family)) if family in BUNDLED else False


def quran_family() -> str:
    """The font for Quran verse captions: QURAN_FONT when its file is here or Qt has it, else the stock font."""
    if is_bundled(QURAN_FONT):
        return QURAN_FONT
    if _qt_ready():
        from PySide6.QtGui import QFontDatabase
        if QFontDatabase.hasFamily(QURAN_FONT):
            return QURAN_FONT
    return STOCK_FAMILY


def is_urdu(text: str) -> bool:
    """Whether ``text`` is Urdu: an Urdu letter in it and more Arabic-script letters than Latin ones."""
    text = str(text or "")
    if not URDU_LETTERS.intersection(text):
        return False
    return len(_ARABIC_SCRIPT.findall(text)) > len(_LATIN.findall(text))


def default_family(family: str, text: str, *, translated: bool = False) -> str:
    """The font Cutroom uses for ``text`` when it picks one itself: URDU_FONT for Urdu words while ``family`` is
    still the stock font; any font chosen by the owner or a Brand Kit is kept. ``translated`` (a caption translated
    from Urdu): Noto Nastaliq Urdu goes back to the stock font when the new words have no Urdu or Arabic letters."""
    family = family or STOCK_FAMILY
    if family == STOCK_FAMILY and is_urdu(text):
        return URDU_FONT
    if translated and family == URDU_FONT and not _ARABIC_SCRIPT.search(str(text or "")):
        return STOCK_FAMILY
    return family


__all__ = ["ARABIC_FONT", "BUNDLED", "ENGLISH_FONT", "FONTS_DIR", "NASKH_FONT", "NASTALIQ_FONT", "QURAN_FONT",
           "SERIF_ACCENT_FONT", "STOCK_FAMILY", "URDU_FONT", "URDU_LETTERS", "bundled_folders", "default_family",
           "ensure", "font_files", "is_bundled", "is_urdu", "quran_family", "register"]
