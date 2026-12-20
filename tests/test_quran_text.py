"""The verified Quran text and the owner's Kanzul Iman file (quran_text.py; decisions X3, X4).

No network: a download is tested with a fake fetch and with sockets switched off. The Kanzul Iman file of these
tests is a small made-up file with the right structure (6,236 short lines) in a temporary folder."""

import hashlib
from pathlib import Path
import shutil
import socket
import tempfile
import unittest
from unittest import mock

import quran_text
from quran_text import KanzulIman, QuranText

REPO = Path(__file__).resolve().parent.parent
BASMALA_URDU = "اللہ کے نام سے شروع جو بہت مہربان رحمت والا"


def fake_kanzul_iman(*, basmala: str = BASMALA_URDU, drop: tuple | None = None, footer: bool = True) -> bytes:
    """A made-up translation file in Tanzil's "sura|verse|text" format (the real one never enters the tests)."""
    lines = []
    for sura, count in enumerate(quran_text.VERSE_COUNTS, 1):
        for verse in range(1, count + 1):
            if drop == (sura, verse):
                continue
            text = basmala if (sura, verse) == (1, 1) else f"ترجمہ {sura}:{verse} آزمائشی سطر"
            lines.append(f"{sura}|{verse}|{text}")
    if footer:
        lines += ["", "", "#  Quran Translation", "#  ID: ur.kanzuliman", "#  Source: Tanzil.net"]
    return ("\n".join(lines) + "\n").encode("utf-8")


class NoNetwork:
    """Any socket opened inside the block fails the test."""

    def __enter__(self):
        self.patch = mock.patch.object(socket, "socket",
                                       side_effect=AssertionError("The tests must not use the network"))
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()
        return False


class QuranTextTests(unittest.TestCase):
    def test_the_shipped_file_is_tanzils_copy_with_114_suras_and_6236_verses(self):
        data = quran_text.TEXT_FILE.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), quran_text.TEXT_SHA256)
        self.assertIn(b"Tanzil Quran Text (Uthmani, Version 1.1)", data)
        quran = quran_text.load()
        self.assertEqual(len(quran), 6236)
        counts = {}
        for sura, _verse, _text in quran.verses():
            counts[sura] = counts.get(sura, 0) + 1
        self.assertEqual([counts[sura] for sura in range(1, 115)], list(quran_text.VERSE_COUNTS))
        self.assertEqual(sum(quran_text.VERSE_COUNTS), 6236)
        self.assertEqual(len(quran_text.SURA_NAMES), 114)

    def test_every_verse_is_returned_exactly_as_it_stands_in_the_file(self):
        raw = quran_text.TEXT_FILE.read_bytes().decode("utf-8")
        quran = quran_text.load()
        missing = [(sura, verse) for sura, verse, text in quran.verses() if f'text="{text}"' not in raw]
        self.assertEqual(missing, [])
        self.assertTrue(all(text == text.strip() and "  " not in text for _s, _v, text in quran.verses()))

    def test_the_basmala_is_kept_apart_from_verse_one(self):
        quran = quran_text.load()
        basmala = quran.verse(1, 1)
        self.assertEqual(quran.bismillah(2), basmala)
        self.assertEqual(quran.verse(112, 0), basmala)
        self.assertFalse(quran.verse(2, 1).startswith(basmala[:4]))
        for sura in (1, 9):
            with self.assertRaises(ValueError):
                quran.bismillah(sura)
        with self.assertRaises(ValueError):
            quran.verse(1, 8)

    def test_references_in_plain_words(self):
        self.assertEqual(quran_text.reference(2, 255), "Al-Baqarah 2:255")
        self.assertEqual(quran_text.reference(1, 2, 4), "Al-Fatiha 1:2-4")
        self.assertEqual(quran_text.reference(2, 255, partial=True), "Al-Baqarah 2:255 (part)")
        self.assertEqual(quran_text.reference(112, 0), "Bismillah (Al-Ikhlas)")
        with self.assertRaises(ValueError):
            quran_text.reference(115, 1)

    def test_a_changed_text_file_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "quran-uthmani.xml"
            data = bytearray(quran_text.TEXT_FILE.read_bytes())
            data[-20] = ord(" ") if data[-20] != ord(" ") else ord("x")
            copy.write_bytes(bytes(data))
            with self.assertRaisesRegex(ValueError, "not the verified Tanzil copy"):
                QuranText(copy)
            with self.assertRaisesRegex(ValueError, "missing"):
                QuranText(Path(folder) / "none.xml")

    def test_the_notice_names_tanzil_links_to_it_and_copies_its_block(self):
        notice = (quran_text.RESOURCE_DIR / "NOTICE.txt").read_text(encoding="utf-8")
        raw = quran_text.TEXT_FILE.read_text(encoding="utf-8")
        start = raw.index("# PLEASE DO NOT REMOVE")
        end = raw.index("#====", raw.index("Please check updates"))
        self.assertIn(raw[start:end], notice)
        self.assertIn("https://tanzil.net", notice)
        self.assertIn("not under the GPL", notice)
        self.assertIn("-text", (quran_text.RESOURCE_DIR / ".gitattributes").read_text(encoding="utf-8"))

    def test_no_kanzul_iman_file_is_in_the_repository(self):
        found = [path for path in (REPO / "resources").rglob("*") if "kanzul" in path.name.lower()]
        self.assertEqual(found, [])


class KanzulImanTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-quran-test-"))
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write(self, data: bytes) -> Path:
        path = self.folder / "my-copy.txt"
        path.write_bytes(data)
        return path

    def test_an_imported_copy_is_checked_kept_with_its_checksum_and_read_exactly(self):
        kanzul = KanzulIman(self.folder / "data")
        self.assertFalse(kanzul.available())
        self.assertIsNone(kanzul.line(2, 255))
        self.assertIn("not on this PC", kanzul.status())
        data = fake_kanzul_iman()
        record = kanzul.import_file(self.write(data))
        self.assertEqual(record["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(record["verses"], 6236)
        self.assertFalse(record["tanzil_copy"])
        self.assertTrue(kanzul.available())
        self.assertEqual(kanzul.file.read_bytes(), data, "Kept byte for byte")
        self.assertEqual(kanzul.file.parent, self.folder / "data" / "quran")
        self.assertEqual(kanzul.line(2, 255), "ترجمہ 2:255 آزمائشی سطر")
        self.assertEqual(kanzul.line(112, 0), BASMALA_URDU, "The Basmala before a sura has the Basmala's line")
        self.assertIn("ready (your copy", kanzul.status())
        fresh = KanzulIman(self.folder / "data")
        self.assertEqual(fresh.line(114, 6), "ترجمہ 114:6 آزمائشی سطر")

    def test_wrong_files_are_refused(self):
        kanzul = KanzulIman(self.folder / "data")
        cases = {
            "verses in sura 2": fake_kanzul_iman(drop=(2, 286)),
            "Kanz ul Irfan": fake_kanzul_iman(basmala="اللہ کے نام سے شروع جو نہایت مہربان ، رحمت والاہے۔"),
            "not .sura.verse.text.": b"1|1|text\nthis is not a verse line\n",
            "not UTF-8": "1|1|نام".encode("utf-16"),
            "114 suras": b"1|1|a\n1|2|b\n",
        }
        for expected, data in cases.items():
            with self.subTest(expected=expected):
                with self.assertRaisesRegex(ValueError, expected):
                    kanzul.import_file(self.write(data))
        self.assertFalse(kanzul.available(), "Nothing kept after a refusal")

    def test_a_file_changed_after_its_check_is_refused(self):
        kanzul = KanzulIman(self.folder / "data")
        kanzul.import_file(self.write(fake_kanzul_iman()))
        kanzul.file.write_bytes(fake_kanzul_iman().replace("آزمائشی".encode("utf-8"), "بدلا".encode("utf-8"), 1))
        fresh = KanzulIman(self.folder / "data")
        with self.assertRaisesRegex(ValueError, "changed after it was checked"):
            fresh.load()
        self.assertIsNone(fresh.line(1, 2), "Never a changed line")

    def test_download_uses_tanzils_address_and_checks_the_file_without_network_in_tests(self):
        kanzul = KanzulIman(self.folder / "data")
        asked = []

        def fake_fetch(url, *, cancel_event=None):
            asked.append(url)
            return fake_kanzul_iman()
        with NoNetwork():
            record = kanzul.download(fetch=fake_fetch)
            with self.assertRaisesRegex(ValueError, "Kanz ul Irfan"):
                kanzul.download(fetch=lambda url, cancel_event=None: fake_kanzul_iman(basmala="جو نہایت مہربان"))
        self.assertEqual(asked, [quran_text.KANZUL_IMAN_URL])
        self.assertEqual(record["source"], quran_text.KANZUL_IMAN_URL)
        self.assertTrue(kanzul.available(), "A refused second download leaves the checked file in place")

    def test_the_terms_shown_before_a_download_name_the_source_and_the_condition(self):
        terms = quran_text.KANZUL_IMAN_TERMS
        for words in ("Tanzil.net", "non-commercial", quran_text.KANZUL_IMAN_URL, "6,236", "never replaced"):
            self.assertIn(words, terms)


if __name__ == "__main__":
    unittest.main()
