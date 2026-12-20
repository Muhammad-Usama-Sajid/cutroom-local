"""The verified Quran text and the Kanzul Iman Urdu translation (plan v2 Phase C, "Exact Quran verse captions and
protection"; decisions X3, X4; research: docs/research/KANZUL_IMAN.md and docs/research/QURAN_TEXT.md).

Two sources, kept apart on purpose:

1. QuranText - Tanzil's Uthmani Arabic text (resources/quran/quran-uthmani.xml), shipped UNCHANGED with Tanzil's
   notice (resources/quran/NOTICE.txt). Tanzil allows verbatim copies in any application with its source named and a
   link to tanzil.net; changing the text is not allowed. The file is checked against its SHA-256 before it is read,
   and its structure (114 suras, 6,236 verses, the standard count of every sura) on every load. Every verse text this
   module returns is the file's attribute value exactly: nothing is normalised, joined or split here. Matching works
   on a separate folded copy in memory (quran_match.py).

2. KanzulIman - the Urdu translation by Ahmed Raza Khan, Tanzil's file "ur.kanzuliman". Tanzil gives its translation
   files "for non-commercial purposes only", so it is NEVER in the repository or the installer: it lives only in the
   owner's data folder (<data>/quran/), downloaded from Tanzil when the owner asks and agrees to the terms, or imported
   from his own copy. Either way it is checked (6,236 verses, the count of every sura, not the Kanz ul Irfan wording)
   and its SHA-256 is stored; a file that changed after the check is refused. There is no fallback to another
   translation: without the file, captions show the Arabic and its reference only.
"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from xml.etree import ElementTree

RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "resources" / "quran"
TEXT_FILE = RESOURCE_DIR / "quran-uthmani.xml"
# The file exactly as Tanzil served it on 13 November 2026 (docs/research/QURAN_TEXT.md). A different file is refused.
TEXT_SHA256 = "8c5aeae20363a98f6963720d29fce040ca8b56a8e75f8b564c257fce7f6d0417"
TEXT_URL = ("https://tanzil.net/pub/download/index.php?marks=true&sajdah=true&tatweel=true&quranType=uthmani"
            "&outType=xml&agree=true")
TEXT_CREDIT = "Quran text: Tanzil Project (https://tanzil.net)"

SURA_COUNT = 114
VERSE_TOTAL = 6236
# The number of verses of each sura (the standard Kufan count used by Tanzil and Kanzul Iman), checked on every load.
VERSE_COUNTS = (
    7, 286, 200, 176, 120, 165, 206, 75, 129, 109, 123, 111, 43, 52, 99, 128, 111, 110, 98, 135, 112, 78, 118, 64, 77,
    227, 93, 88, 69, 60, 34, 30, 73, 54, 45, 83, 182, 88, 75, 85, 54, 53, 89, 59, 37, 35, 38, 29, 18, 45, 60, 49, 62,
    55, 78, 96, 29, 22, 24, 13, 14, 11, 11, 18, 12, 12, 30, 52, 52, 44, 28, 28, 20, 56, 40, 31, 50, 40, 46, 42, 29,
    19, 36, 25, 22, 17, 19, 26, 30, 20, 15, 21, 11, 8, 8, 19, 5, 8, 8, 11, 11, 8, 3, 9, 5, 4, 7, 3, 6, 3, 5, 4, 5, 6)
# English transliterations of the sura names, for references such as "Al-Baqarah 2:255".
SURA_NAMES = (
    "Al-Fatiha", "Al-Baqarah", "Al-Imran", "An-Nisa", "Al-Ma'idah", "Al-An'am", "Al-A'raf", "Al-Anfal", "At-Tawbah",
    "Yunus", "Hud", "Yusuf", "Ar-Ra'd", "Ibrahim", "Al-Hijr", "An-Nahl", "Al-Isra", "Al-Kahf", "Maryam", "Ta-Ha",
    "Al-Anbiya", "Al-Hajj", "Al-Mu'minun", "An-Nur", "Al-Furqan", "Ash-Shu'ara", "An-Naml", "Al-Qasas", "Al-Ankabut",
    "Ar-Rum", "Luqman", "As-Sajdah", "Al-Ahzab", "Saba", "Fatir", "Ya-Sin", "As-Saffat", "Sad", "Az-Zumar", "Ghafir",
    "Fussilat", "Ash-Shura", "Az-Zukhruf", "Ad-Dukhan", "Al-Jathiyah", "Al-Ahqaf", "Muhammad", "Al-Fath",
    "Al-Hujurat", "Qaf", "Adh-Dhariyat", "At-Tur", "An-Najm", "Al-Qamar", "Ar-Rahman", "Al-Waqi'ah", "Al-Hadid",
    "Al-Mujadilah", "Al-Hashr", "Al-Mumtahanah", "As-Saff", "Al-Jumu'ah", "Al-Munafiqun", "At-Taghabun", "At-Talaq",
    "At-Tahrim", "Al-Mulk", "Al-Qalam", "Al-Haqqah", "Al-Ma'arij", "Nuh", "Al-Jinn", "Al-Muzzammil", "Al-Muddaththir",
    "Al-Qiyamah", "Al-Insan", "Al-Mursalat", "An-Naba", "An-Nazi'at", "Abasa", "At-Takwir", "Al-Infitar",
    "Al-Mutaffifin", "Al-Inshiqaq", "Al-Buruj", "At-Tariq", "Al-A'la", "Al-Ghashiyah", "Al-Fajr", "Al-Balad",
    "Ash-Shams", "Al-Layl", "Ad-Duha", "Ash-Sharh", "At-Tin", "Al-Alaq", "Al-Qadr", "Al-Bayyinah", "Az-Zalzalah",
    "Al-Adiyat", "Al-Qari'ah", "At-Takathur", "Al-Asr", "Al-Humazah", "Al-Fil", "Quraysh", "Al-Ma'un", "Al-Kawthar",
    "Al-Kafirun", "An-Nasr", "Al-Masad", "Al-Ikhlas", "Al-Falaq", "An-Nas")
NO_BISMILLAH = (1, 9)  # Al-Fatiha's Basmala is its verse 1; At-Tawbah has none.


def sura_name(sura: int) -> str:
    """The sura's English transliteration ("Al-Baqarah")."""
    if type(sura) is not int or not 1 <= sura <= SURA_COUNT:
        raise ValueError(f"There is no sura {sura}: suras are numbered 1 to {SURA_COUNT}.")
    return SURA_NAMES[sura - 1]


def reference(sura: int, first: int, last: int | None = None, *, partial: bool = False) -> str:
    """A verse reference in plain words: "Al-Baqarah 2:255", "Al-Fatiha 1:2-4", "Al-Baqarah 2:255 (part)". Verse 0 is
    the Basmala recited before a sura (not a numbered verse there): "Bismillah (Al-Ikhlas)"."""
    name = sura_name(sura)
    last = first if last is None else last
    if first == 0:
        return f"Bismillah ({name})"
    verses = f"{first}" if last == first else f"{first}-{last}"
    return f"{name} {sura}:{verses}" + (" (part)" if partial else "")


def file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_counts(counts: dict[int, int], what: str) -> None:
    """Refuse a text whose suras or verse counts are not the standard ones (114 suras, 6,236 verses)."""
    if sorted(counts) != list(range(1, SURA_COUNT + 1)):
        raise ValueError(f"{what} does not have the 114 suras.")
    wrong = [sura for sura in counts if counts[sura] != VERSE_COUNTS[sura - 1]]
    if wrong:
        sura = wrong[0]
        raise ValueError(f"{what} has {counts[sura]} verses in sura {sura}; it should have {VERSE_COUNTS[sura - 1]}.")
    if sum(counts.values()) != VERSE_TOTAL:
        raise ValueError(f"{what} does not have the 6,236 verses.")


class QuranText:
    """The verified Arabic text, read from Tanzil's file after its checksum and structure are checked."""

    def __init__(self, path=None, *, expected_sha256: str | None = TEXT_SHA256):
        path = Path(path or TEXT_FILE)
        try:
            data = path.read_bytes()
        except OSError as error:
            raise ValueError(f"The Quran text file is missing ({path.name}). Reinstall Cutroom Local.") from error
        if expected_sha256 and hashlib.sha256(data).hexdigest() != expected_sha256:
            raise ValueError("The Quran text file is not the verified Tanzil copy (its checksum differs). "
                             "Reinstall Cutroom Local; the text is never used once it has changed.")
        root = ElementTree.fromstring(data)
        self.path = path
        self._verses: dict[tuple[int, int], str] = {}
        self._order: list[tuple[int, int]] = []
        self._bismillah: dict[int, str] = {}
        self._arabic_names: dict[int, str] = {}
        counts: dict[int, int] = {}
        for sura_node in root.iter("sura"):
            sura = int(sura_node.get("index", "0"))
            self._arabic_names[sura] = sura_node.get("name", "")
            for aya in sura_node.iter("aya"):
                verse = int(aya.get("index", "0"))
                text = aya.get("text", "")
                if not text or (sura, verse) in self._verses or verse != counts.get(sura, 0) + 1:
                    raise ValueError(f"The Quran text file is damaged near {sura}:{verse}.")
                counts[sura] = verse
                self._verses[(sura, verse)] = text
                self._order.append((sura, verse))
                if aya.get("bismillah"):
                    self._bismillah[sura] = aya.get("bismillah")
        check_counts(counts, "The Quran text file")

    def verse(self, sura: int, verse: int) -> str:
        """The verified text of one verse, exactly as in Tanzil's file. Verse 0 is the Basmala recited before a sura
        other than Al-Fatiha and At-Tawbah (Tanzil keeps it beside verse 1, not inside it)."""
        if verse == 0:
            return self.bismillah(sura)
        try:
            return self._verses[(sura, verse)]
        except KeyError:
            raise ValueError(f"There is no verse {sura}:{verse}.") from None

    def bismillah(self, sura: int) -> str:
        if sura in NO_BISMILLAH or sura not in self._bismillah:
            raise ValueError(f"Sura {sura} has no Basmala before its first verse.")
        return self._bismillah[sura]

    def verses(self):
        """(sura, verse, text) for all 6,236 verses in order."""
        for key in self._order:
            yield key[0], key[1], self._verses[key]

    def verse_count(self, sura: int) -> int:
        sura_name(sura)
        return VERSE_COUNTS[sura - 1]

    def arabic_name(self, sura: int) -> str:
        sura_name(sura)
        return self._arabic_names.get(sura, "")

    def __len__(self) -> int:
        return len(self._order)


@lru_cache(maxsize=1)
def load() -> QuranText:
    """The shipped text, read once per process."""
    return QuranText()


# ----------------------------------------------------------------------------- Kanzul Iman (the owner's data folder)
KANZUL_IMAN_URL = "https://tanzil.net/trans/?transID=ur.kanzuliman&type=txt-2"
KANZUL_IMAN_PAGE = "https://tanzil.net/trans/"
# The copy measured for docs/research/KANZUL_IMAN.md on 12 November 2026 (Tanzil's last change: 17 March 2011).
KANZUL_IMAN_TANZIL_SHA256 = "b946a4072c9dd2ca2e302283b78b8c3e47a7ff98a90c8da6ff663a33703af801"
KANZUL_IMAN_MAX_BYTES = 8 * 1024 * 1024
KANZUL_IMAN_CREDIT = "Urdu: Kanzul Iman, Ahmed Raza Khan (text from Tanzil.net, https://tanzil.net/trans/)"
# The plain-English explanation shown before a download (decision X4; Tanzil's terms of 12 November 2026).
KANZUL_IMAN_TERMS = (
    "Cutroom will download the Kanzul Iman Urdu translation (by Ahmed Raza Khan) from Tanzil.net:\n"
    f"{KANZUL_IMAN_URL}\n\n"
    "Tanzil's terms say its translation files are \"for non-commercial purposes only. If used otherwise, you need to "
    "obtain necessary permission from the translator or the publisher.\" The translator died in 1921, so the words "
    "are very likely free of copyright, but Tanzil's condition is on its file. If your videos earn money, you decide "
    "whether to use it or to ask for permission first.\n\n"
    "The file stays only on this PC, in Cutroom's data folder. It is never shared, never put in the installer, and "
    "never replaced by another translation. Cutroom checks that it has all 6,236 verses and keeps its checksum.\n\n"
    "Do you agree to these terms and want to download it now?")
# Kanz ul Irfan (a different, modern translation) starts its Basmala with this word; Kanzul Iman does not (research
# section 5, trap 1). An imported file with it is refused.
KANZ_UL_IRFAN_MARK = "نہایت"


def parse_translation(data: bytes) -> dict[tuple[int, int], str]:
    """{(sura, verse): text} from a Tanzil translation file ("sura|verse|text" lines, "#" comments). Refuses a file
    that is not UTF-8 text, has a line it cannot read, or lacks the standard 114 suras and 6,236 verses."""
    if not isinstance(data, bytes) or len(data) > KANZUL_IMAN_MAX_BYTES:
        raise ValueError("This is not a Kanzul Iman text file (it is too large).")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("This file is not UTF-8 text. Choose Tanzil's \"Text (with aya numbers)\" file.") from None
    lines: dict[tuple[int, int], str] = {}
    counts: dict[int, int] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split("|", 2)
        if len(parts) != 3 or not parts[0].strip().isdigit() or not parts[1].strip().isdigit():
            raise ValueError(f"Line {number} is not \"sura|verse|text\". Choose Tanzil's \"Text (with aya numbers)\" "
                             "file.")
        sura, verse = int(parts[0]), int(parts[1])
        if not parts[2].strip():
            raise ValueError(f"Verse {sura}:{verse} has no text.")
        if (sura, verse) in lines or not 1 <= sura <= SURA_COUNT or verse != counts.get(sura, 0) + 1:
            raise ValueError(f"Verse {sura}:{verse} is out of order or repeated.")
        counts[sura] = verse
        lines[(sura, verse)] = parts[2]
    check_counts(counts, "This translation file")
    if KANZ_UL_IRFAN_MARK in lines[(1, 1)]:
        raise ValueError("This file looks like Kanz ul Irfan, a different translation, not Kanzul Iman. Cutroom uses "
                         "Kanzul Iman only.")
    return lines


def fetch_url(url: str, *, cancel_event=None, timeout: float = 60.0) -> bytes:
    """Download ``url`` (the owner asked for it). Used only by KanzulIman.download; never by the tests."""
    from urllib.request import Request, urlopen
    request = Request(url, headers={"User-Agent": "Cutroom Local"})
    chunks, size = [], 0
    with urlopen(request, timeout=timeout) as response:  # noqa: S310 - a fixed https address
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("Download cancelled.")
            block = response.read(1 << 16)
            if not block:
                break
            size += len(block)
            if size > KANZUL_IMAN_MAX_BYTES:
                raise ValueError("The download is larger than a Kanzul Iman file can be.")
            chunks.append(block)
    return b"".join(chunks)


class KanzulIman:
    """The owner's Kanzul Iman file in <data>/quran/: ur.kanzuliman.txt and its check record ur.kanzuliman.json."""

    FILE_NAME = "ur.kanzuliman.txt"
    RECORD_NAME = "ur.kanzuliman.json"

    def __init__(self, data_dir):
        self.folder = Path(data_dir) / "quran"
        self.file = self.folder / self.FILE_NAME
        self.record_file = self.folder / self.RECORD_NAME
        self._lines: dict[tuple[int, int], str] | None = None

    def record(self) -> dict | None:
        """The stored check (sha256, verses, source, saved, tanzil_copy), or None when there is no checked file."""
        try:
            data = json.loads(self.record_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("sha256"), str) else None

    def available(self) -> bool:
        record = self.record()
        return record is not None and self.file.is_file()

    def status(self) -> str:
        """One plain sentence for the dialog."""
        record = self.record()
        if record is None or not self.file.is_file():
            return "Kanzul Iman (Urdu): not on this PC. Captions show the Arabic and its reference only."
        origin = "Tanzil's copy" if record.get("tanzil_copy") else "your copy"
        return f"Kanzul Iman (Urdu): ready ({origin}, 6,236 verses checked on {record.get('saved', '?')[:10]})."

    def load(self) -> dict[tuple[int, int], str]:
        """The checked lines. A file that changed after its check is refused (checksum)."""
        if self._lines is not None:
            return self._lines
        record = self.record()
        if record is None or not self.file.is_file():
            raise ValueError("Kanzul Iman is not on this PC. Use Get Kanzul Iman (Urdu)... or Import a Copy...")
        data = self.file.read_bytes()
        if hashlib.sha256(data).hexdigest() != record["sha256"]:
            raise ValueError("The Kanzul Iman file changed after it was checked. Get or import it again.")
        self._lines = parse_translation(data)
        return self._lines

    def line(self, sura: int, verse: int) -> str | None:
        """The Urdu line of a verse, exactly as in the file; None without a checked file. Verse 0 (the Basmala
        recited before a sura) has the translation of the Basmala, verse 1:1."""
        try:
            lines = self.load()
        except ValueError:
            return None
        return lines.get((1, 1) if verse == 0 else (sura, verse))

    def install(self, data: bytes, *, source: str) -> dict:
        """Check ``data`` and keep it with its record (written beside it, the file first). Returns the record."""
        parse_translation(data)
        digest = hashlib.sha256(data).hexdigest()
        record = {"sha256": digest, "verses": VERSE_TOTAL, "source": source,
                  "saved": datetime.now().isoformat(timespec="seconds"),
                  "tanzil_copy": digest == KANZUL_IMAN_TANZIL_SHA256, "credit": KANZUL_IMAN_CREDIT}
        self.folder.mkdir(parents=True, exist_ok=True)
        _write_atomic(self.file, data)
        _write_atomic(self.record_file, json.dumps(record, indent=1, ensure_ascii=False).encode("utf-8"))
        self._lines = None
        return record

    def import_file(self, path) -> dict:
        """The owner's own copy (Tanzil's "Text (with aya numbers)" format), checked like a download."""
        path = Path(path)
        if not path.is_file() or path.stat().st_size > KANZUL_IMAN_MAX_BYTES:
            raise ValueError("Choose a Kanzul Iman text file (sura|verse|text lines).")
        return self.install(path.read_bytes(), source=f"imported from {path.name}")

    def download(self, *, fetch=None, cancel_event=None) -> dict:
        """Download from Tanzil.net (only after the owner agreed to KANZUL_IMAN_TERMS) and install the checked file."""
        fetch = fetch or fetch_url
        data = fetch(KANZUL_IMAN_URL, cancel_event=cancel_event)
        return self.install(data, source=KANZUL_IMAN_URL)


def _write_atomic(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


__all__ = ["KANZUL_IMAN_CREDIT", "KANZUL_IMAN_TERMS", "KANZUL_IMAN_URL", "KanzulIman", "NO_BISMILLAH", "QuranText",
           "SURA_NAMES", "TEXT_CREDIT", "TEXT_FILE", "TEXT_SHA256", "VERSE_COUNTS", "VERSE_TOTAL", "check_counts",
           "fetch_url", "file_sha256", "load", "parse_translation", "reference", "sura_name"]
