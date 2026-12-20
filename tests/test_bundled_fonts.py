"""Cutroom's own fonts (fonts.py, resources/fonts; the owner's decisions 43, 46 and 51 of 14 November 2026): the
files match their README, Qt finds every family after registration, Urdu is drawn in Noto Nastaliq Urdu, Quran verse
captions use the Quran font, Urdu captions and map labels pick Nastaliq by themselves, maps are English by default.
No network."""

import hashlib
import os
from pathlib import Path
import re
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")

from PySide6.QtGui import QFont, QFontDatabase, QFontInfo, QImage
from PySide6.QtWidgets import QApplication

import command_catalog
from command_fixtures import basic, fixture_template_store
from effects import Graphic
import fonts
from graphics_renderer import render_graphic
import maps
import motion_templates
import quran_captions
from quran_captions import TRANSLATION_TRACK, VERSE_TRACK
import quran_text
import thumbnail_composer

APP = QApplication.instance() or QApplication([])
command_catalog.install_commands()
README = fonts.FONTS_DIR / "README.md"
FAMILIES = ("Noto Nastaliq Urdu", "Gulzar", "Noto Naskh Arabic", "Amiri", "Noto Sans", "Amiri Quran", "Anton",
            "Mr Dafoe", "Krona One", "Instrument Serif", "Montserrat")
URDU = "صبر ایمان کا آدھا حصہ ہے"


def readme_rows() -> dict[str, tuple[int, str]]:
    """{path under resources/fonts: (bytes, SHA-256)} from the README's file table."""
    rows = {}
    for line in README.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) == 5 and re.fullmatch(r"[0-9a-f]{64}", cells[4]):
            rows[cells[0]] = (int(cells[3]), cells[4])
    return rows


_SAVED = []


def setUpModule():
    _SAVED.append(fonts.state())


def tearDownModule():
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it (the leak guard counts it).


class FontRegistrationMixin:
    """Fonts this test adds to Qt go again after it (the leak guard counts Qt's font list)."""

    def keep_qt_fonts(self):
        self.addCleanup(fonts.restore, fonts.state())


class BundledFileTests(unittest.TestCase):
    def test_every_file_matches_the_readme_and_every_family_keeps_its_licence(self):
        rows = readme_rows()
        on_disk = sorted(path.relative_to(fonts.FONTS_DIR).as_posix() for path in fonts.FONTS_DIR.rglob("*")
                         if path.is_file() and path.name != "README.md")
        self.assertEqual(sorted(rows), on_disk, "The README lists every file, and only those")
        for name, (size, digest) in rows.items():
            data = (fonts.FONTS_DIR / name).read_bytes()
            self.assertEqual(len(data), size, name)
            self.assertEqual(hashlib.sha256(data).hexdigest(), digest, name)
        for family, folder in fonts.BUNDLED.items():
            licence = fonts.FONTS_DIR / folder / "OFL.txt"
            self.assertTrue(licence.is_file(), family)
            self.assertIn("SIL Open Font License", licence.read_text(encoding="utf-8"), family)
            self.assertTrue(fonts.font_files(family=family), family)
        self.assertEqual(set(fonts.BUNDLED), set(FAMILIES))

    def test_the_licences_inside_the_font_files_allow_shipping_them(self):
        import font_licences
        for path in fonts.font_files():
            for face in font_licences.read_font(path):
                self.assertEqual(face.open_licence, "SIL Open Font License", path.name)
                self.assertEqual(face.fs_type, 0, f"{path.name}: installable embedding")
                self.assertIn(face.family, FAMILIES)

    def test_dependencies_list_every_family(self):
        text = (Path(__file__).resolve().parents[1] / "DEPENDENCIES.md").read_text(encoding="utf-8")
        for family in FAMILIES:
            self.assertTrue(f"| {family} (" in text, f"No DEPENDENCIES.md row for {family}")
        self.assertTrue("KFGQPC" in text, "Why the King Fahd Complex's Quran font is not shipped")


class RegistrationTests(FontRegistrationMixin, unittest.TestCase):
    def setUp(self):
        self.keep_qt_fonts()

    def test_qt_finds_every_family_after_registration(self):
        found = fonts.register()
        for family in FAMILIES:
            self.assertIn(family, found)
            self.assertTrue(QFontDatabase.hasFamily(family), family)
            self.assertEqual(QFontInfo(QFont(family)).family(), family, f"Qt draws {family} itself, no fallback")
        self.assertEqual(fonts.register(), found, "Each file is added once")
        self.assertTrue(QFontDatabase.WritingSystem.Arabic in QFontDatabase.writingSystems("Noto Nastaliq Urdu"))
        self.assertTrue(QFont.substitutes("Segoe UI"), "Where Segoe UI is missing, a named font stands in")
        if not QFontDatabase.hasFamily("Segoe UI"):  # Qt's offscreen platform without the Windows fonts
            self.assertEqual(QFontInfo(QFont("Segoe UI")).family(), "Noto Sans")

    def test_the_renderer_registers_a_bundled_family_by_itself(self):
        def graphic(family):
            return Graphic(kind="text", text=URDU, x=20, y=20, width=760, height=260, font_family=family,
                           font_size=64, color="#ffffff", alignment="center")
        with tempfile.TemporaryDirectory(prefix="cutroom-fonts-") as folder:
            nastaliq = QImage(str(render_graphic(graphic("Noto Nastaliq Urdu"), 800, 300, Path(folder) / "a.png")))
            self.assertTrue(QFontDatabase.hasFamily("Noto Nastaliq Urdu"), "graphics_renderer called fonts.ensure")
            naskh = QImage(str(render_graphic(graphic("Amiri"), 800, 300, Path(folder) / "b.png")))
        self.assertTrue(fonts.ensure("Noto Nastaliq Urdu"))
        self.assertFalse(fonts.ensure("Some Font Cutroom Does Not Ship"))

        def ink(image):
            return {(x, y) for y in range(0, image.height(), 2) for x in range(0, image.width(), 2)
                    if image.pixelColor(x, y).alpha() > 60}
        drawn, other = ink(nastaliq), ink(naskh)
        self.assertGreater(len(drawn), 200, "The Urdu words are drawn")
        self.assertGreater(len(drawn ^ other), len(drawn) // 3, "Nastaliq looks different from a Naskh fallback")

    def test_the_self_test_adds_cutroom_fonts_too(self):
        import self_test
        from unittest import mock
        with tempfile.TemporaryDirectory(prefix="cutroom-no-windows-fonts-") as empty, \
                mock.patch.dict(os.environ, {"WINDIR": empty, "LOCALAPPDATA": empty}):
            self_test._load_fonts()  # No Windows font folder here: only Cutroom's own fonts are added.
        for family in FAMILIES:
            self.assertTrue(QFontDatabase.hasFamily(family), family)


class DefaultFontTests(unittest.TestCase):
    def test_urdu_words_in_the_stock_font_get_nastaliq_and_a_chosen_font_is_kept(self):
        self.assertTrue(fonts.is_urdu(URDU))
        self.assertFalse(fonts.is_urdu("Patience is half of faith"))
        self.assertFalse(fonts.is_urdu(quran_text.load().verse(1, 1)), "Quranic Arabic is not Urdu")
        self.assertEqual(fonts.default_family("Segoe UI", URDU), "Noto Nastaliq Urdu")
        self.assertEqual(fonts.default_family("", URDU), "Noto Nastaliq Urdu")
        self.assertEqual(fonts.default_family("Segoe UI", "Patience"), "Segoe UI")
        self.assertEqual(fonts.default_family("Jameel Noori Nastaleeq", URDU), "Jameel Noori Nastaleeq",
                         "An installed font the owner chose wins")
        self.assertEqual(fonts.default_family("Noto Nastaliq Urdu", "Patience", translated=True), "Segoe UI")
        self.assertEqual(fonts.default_family("Noto Nastaliq Urdu", "Patience"), "Noto Nastaliq Urdu")

    def test_captions_from_cues_pick_nastaliq_for_urdu_only(self):
        editor, _refs = basic()
        payload = motion_templates.default_caption(editor.project)
        ids = editor.insert_caption_template(payload, [[20000, 21500, URDU], [22000, 24000, "Patience"]])
        families = [editor.project.source(editor.project.clip(i).source_id).graphic.font_family for i in ids]
        self.assertEqual(families, ["Noto Nastaliq Urdu", "Segoe UI"])
        payload["graphic"]["font_family"] = "Georgia"  # A Brand Kit's or a saved template's font.
        ids = editor.insert_caption_template(payload, [[30000, 31500, URDU]])
        self.assertEqual(editor.project.source(editor.project.clip(ids[0]).source_id).graphic.font_family, "Georgia")

    def test_captions_translated_into_urdu_get_nastaliq(self):
        editor, _refs = basic()
        editor.insert_caption_template(motion_templates.default_caption(editor.project),
                                       [[20000, 21500, "patience is very important"]])
        result = editor.translate_captions("ur", engine="fake")
        track = next(t for t in editor.project.tracks if t.name == result["track"])
        graphics = [editor.project.source(c.source_id).graphic for c in editor.project.clips if c.track_id == track.id]
        self.assertTrue(graphics and all(fonts.is_urdu(g.text) for g in graphics), [g.text for g in graphics])
        self.assertEqual({g.font_family for g in graphics}, {"Noto Nastaliq Urdu"})
        back = editor.translate_captions("en", clip_ids=[c.id for c in editor.project.clips if c.track_id == track.id],
                                         engine="fake")
        english = next(t for t in editor.project.tracks if t.name == back["track"])
        families = {editor.project.source(c.source_id).graphic.font_family for c in editor.project.clips
                    if c.track_id == english.id}
        self.assertEqual(families, {"Segoe UI"}, "English words go back to the stock font")


class QuranFontTests(unittest.TestCase):
    def test_verse_captions_use_the_quran_font_and_keep_the_verified_words(self):
        self.assertEqual(fonts.quran_family(), "Amiri Quran")
        editor, refs = basic()
        editor.quran_translation = type("Kanzul", (), {"line": lambda self, sura, verse: f"ترجمہ {sura}:{verse}"})()
        editor.add_quran_captions(refs["v1a"], [{"sura": 1, "first": 1, "last": 2, "start_ms": 1000, "end_ms": 5000,
                                                 "certain": True}])
        project = editor.project
        names = {track.id: track.name for track in project.tracks}
        verses, lines = [], []
        for clip in project.clips:
            graphic = project.source(clip.source_id).graphic
            if names.get(clip.track_id) == VERSE_TRACK:
                verses.append(graphic)
            elif names.get(clip.track_id) == TRANSLATION_TRACK:
                lines.append(graphic)
        self.assertEqual([g.text for g in verses], [quran_text.load().verse(1, v) for v in (1, 2)],
                         "Only the font changes: the verified Uthmani words stay")
        self.assertEqual({g.font_family for g in verses}, {"Amiri Quran"})
        self.assertEqual({g.font_family for g in lines}, {"Noto Nastaliq Urdu"}, "Kanzul Iman in Nastaliq")

    def test_without_the_quran_font_file_the_stock_font_stays(self):
        from unittest import mock
        with mock.patch.object(fonts, "FONTS_DIR", Path(tempfile.gettempdir()) / "cutroom-no-fonts-here"), \
                mock.patch.object(QFontDatabase, "hasFamily", staticmethod(lambda family: False)):
            self.assertEqual(fonts.quran_family(), "Segoe UI")
        self.assertIs(quran_captions.fonts, fonts)


class ThumbnailAndMapTests(FontRegistrationMixin, unittest.TestCase):
    def setUp(self):
        self.keep_qt_fonts()

    def test_an_urdu_thumbnail_title_uses_noto_nastaliq_urdu(self):
        self.assertEqual(thumbnail_composer.title_font(None, URDU), "Noto Nastaliq Urdu")
        self.assertEqual(thumbnail_composer.title_font(None, "Patience"), "Segoe UI")

    def test_map_place_names_are_english_by_default(self):
        self.assertEqual(maps.DEFAULT_LANGUAGE, "en")
        spec = maps.map_spec(region="hejaz", pins=["Madinah"])
        self.assertEqual(spec["language"], "en")
        self.assertEqual(spec["pins"][0]["label"], "Madinah")
        self.assertEqual(maps.resolve_pin("Makkah")["label"], "Makkah")
        template = maps.map_template(spec)
        label = next(s.graphic for s in _sources(template) if s.name == "Label 1")
        self.assertEqual((label.text, label.font_family), ("Madinah", "Segoe UI"))
        self.assertEqual(maps.map_data({"args": {"pins": ["Makkah"]}, "instance_values": {"pin_1": "Makkah"}})
                         ["pins"], ["Makkah"], "An unchanged English label is not stored as an edit")

    def test_urdu_map_labels_use_noto_nastaliq_urdu_in_taller_boxes(self):
        english = maps.map_template(maps.map_spec(region="hejaz", pins=["Madinah"], title="Hijrah"))
        urdu = maps.map_template(maps.map_spec(region="hejaz", pins=["Madinah"], language="ur", title="ہجرت"))
        label = next(s.graphic for s in _sources(urdu) if s.name == "Label 1")
        title = next(s.graphic for s in _sources(urdu) if s.name == "Title")
        self.assertEqual(label.text, "مدینہ منورہ")
        self.assertEqual((label.font_family, title.font_family), ("Noto Nastaliq Urdu", "Noto Nastaliq Urdu"))
        old = next(s.graphic for s in _sources(english) if s.name == "Label 1")
        self.assertAlmostEqual(label.height / old.height, maps.NASTALIQ_LINE / maps.LINE, places=2)
        font = next(p for p in urdu["parameters"] if p["kind"] == "font")
        self.assertEqual(font["default"], "Noto Nastaliq Urdu", "Placing the map keeps the Nastaliq labels")
        self.assertNotIn("brand_role", font, "A Brand Kit's Latin heading font is not put over Urdu labels")
        english_font = next(p for p in english["parameters"] if p["kind"] == "font")
        self.assertEqual((english_font["default"], english_font["brand_role"]), ("Segoe UI", "heading"))
        editor, _refs = basic()
        editor.template_store = fixture_template_store()
        clip_id = editor.insert_map(region="hejaz", pins=["Madinah"], language="ur", start_ms=1000)
        from composition_data import checked_project
        inner = checked_project(editor.project.source(editor.project.clip(clip_id).source_id).graphic.composition)
        texts = {source.name: source.graphic.font_family for source in inner.sources
                 if source.graphic is not None and source.graphic.kind == "text"}
        self.assertEqual(texts, {"Label 1": "Noto Nastaliq Urdu"}, "Placed on the timeline, still Nastaliq")


def _sources(template: dict):
    from composition_data import checked_project
    return checked_project(template["composition"]).sources


if __name__ == "__main__":
    unittest.main()
