"""Motion looks (motion_look.py; the owner's request 102 of 15 November 2026): the "Clean Cards" look from the
reference video as a reusable style - its palette, text roles and fonts, shapes, motion timing, how a Brand Kit
combines with it, and the generators and starter titles taking it. No network."""

from dataclasses import replace
import hashlib
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("CUTROOM_CHECK_UNDO", "1")

from PySide6.QtWidgets import QApplication

import brand_kit
import command_catalog
from command_fixtures import basic
import easing
from effects import EFFECT_SPECS, graphic_from_dict, validate_graphic
import fonts
import motion_look as ml
from motion_templates import starter_title, validate as validate_title
from project import Editor
import template_format

APP = QApplication.instance() or QApplication([])
command_catalog.install_commands()
ROOT = Path(__file__).resolve().parents[1]
# The look's own fonts: family -> folder under resources/fonts (the rows fonts.BUNDLED takes for them).
LOOK_FONTS = {"Anton": "Anton", "Mr Dafoe": "MrDafoe", "Krona One": "KronaOne"}
URDU = "صبر ایمان کا آدھا حصہ ہے"
_SAVED = []


def setUpModule():
    _SAVED.append(fonts.state())


def tearDownModule():
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it (the leak guard counts it).


def with_look_fonts(test):
    """Run ``test`` as if fonts.BUNDLED listed the look's fonts (and put Qt's font list back after it)."""
    def run(self, *args):
        saved = fonts.state()
        try:
            with mock.patch.dict(fonts.BUNDLED, LOOK_FONTS):
                return test(self, *args)
        finally:
            fonts.restore(saved)
    run.__name__ = test.__name__
    return run


class LookTests(unittest.TestCase):
    def test_clean_cards_is_complete_and_has_the_reference_palette(self):
        look = ml.check(ml.look("clean_cards"))
        self.assertIs(ml.look("Clean Cards"), look)
        self.assertIs(ml.look("CLEAN-CARDS"), look)
        # 16 Nov 2026 (OWNER_REQUESTS 114, the "only high-end" rule): four premium looks follow Clean Cards.
        self.assertEqual(ml.names(), ["clean_cards", "glass_blue", "warm_orange", "mono_gold", "fresh_green"])
        self.assertEqual(ml.DEFAULT_LOOK, "clean_cards")
        palette = look.palette
        self.assertEqual((palette["stage"], palette["paper"], palette["cream"], palette["navy"], palette["accent"]),
                         ("#106276", "#eef7fa", "#fdf7e9", "#0d2232", "#fb0000"))
        self.assertEqual(set(palette), set(ml.PALETTE_ROLES))
        loud = [role for role, colour in palette.items() if _saturation(colour) > 0.9 and _lightness(colour) > 0.4]
        self.assertEqual(loud, ["accent"], "One loud accent colour, never more")
        with self.assertRaisesRegex(ValueError, "Unknown motion look: 'Neon'. Choose one of Clean Cards"):
            ml.look("Neon")

    def test_a_broken_look_is_named_by_what_it_misses(self):
        look = ml.CLEAN_CARDS
        broken = replace(look, palette={**look.palette, "accent": "red"},
                         timing={**look.timing, "micro": ml.Timing("Wobble", 400, "")},
                         shapes={key: value for key, value in look.shapes.items() if key != "card_radius"})
        with self.assertRaises(ValueError) as caught:
            ml.check(broken)
        for words in ("the colour 'accent'", "the motion 'micro'", "the shape value 'card_radius'"):
            self.assertIn(words, str(caught.exception))

    def test_motion_roles_are_easing_presets_with_the_reference_timing(self):
        look = ml.CLEAN_CARDS
        self.assertEqual(set(look.timing), set(ml.TIMING_ROLES))
        for role, timing in look.timing.items():
            self.assertEqual(timing.curve, easing.preset_curve(timing.preset), role)
        self.assertTrue(300 <= look.timing["micro"].duration_ms <= 600, "Micro moves are 300-600 ms")
        self.assertEqual(look.stagger_ms, 70)
        self.assertEqual(ml.stagger(look, 4), [0, 70, 140, 210])
        self.assertTrue(easing.overshoots(look.timing["card_rise"].curve), "A card rises and settles")
        self.assertFalse(easing.overshoots(look.timing["line_draw"].curve), "A line draws on without a bounce")
        keys = ml.timing(look, "card_rise").keys(0.0, 1.0, 1000)
        self.assertEqual([(key[0], key[1]) for key in keys], [(1000, 0.0), (1450, 1.0)])
        springs = ml.spring_keys(look, 300.0, 0.0, start_ms=0, fps=30)
        self.assertEqual(springs[-1][1], 0.0)
        self.assertLess(min(value for _, value in springs), 0.0, "The card passes its place a little and settles")
        with self.assertRaisesRegex(ValueError, "The motion role is one of micro"):
            ml.timing(look, "teleport")


class FontTests(unittest.TestCase):
    def test_the_look_fonts_ship_with_their_licence_and_records(self):
        import font_licences
        readme = (fonts.FONTS_DIR / "README.md").read_text(encoding="utf-8")
        dependencies = (ROOT / "DEPENDENCIES.md").read_text(encoding="utf-8")
        for family_name, folder in LOOK_FONTS.items():
            files = sorted((fonts.FONTS_DIR / folder).glob("*.ttf"))
            self.assertEqual(len(files), 1, family_name)
            licence = (fonts.FONTS_DIR / folder / "OFL.txt").read_text(encoding="utf-8")
            self.assertIn("SIL Open Font License", licence, family_name)
            faces = font_licences.read_font(files[0])
            self.assertEqual({face.family for face in faces}, {family_name})
            self.assertTrue(all(face.open_licence == "SIL Open Font License" and face.fs_type == 0 for face in faces))
            digest = hashlib.sha256(files[0].read_bytes()).hexdigest()
            self.assertIn(f"{folder}/{files[0].name} |", readme)
            self.assertIn(digest, readme)
            self.assertIn(f"| {family_name} (", dependencies)
        roles = ml.CLEAN_CARDS.type
        self.assertEqual((roles["headline"].family, roles["script"].family, roles["section"].family),
                         ("Anton", "Montserrat", "Krona One"))  # The key word: the captions' font (2 Dec 2026).
        self.assertEqual((roles["urdu"].family, roles["body"].family), ("Gulzar", "Noto Sans"))

    @with_look_fonts
    def test_a_role_uses_its_own_font_when_cutroom_ships_it(self):
        self.assertEqual(ml.family("clean_cards", "headline"), "Anton")
        self.assertEqual(ml.family("clean_cards", "script", "Truth"), "Montserrat", "no handwriting (2 Dec 2026)")
        self.assertEqual(ml.family("clean_cards", "section"), "Krona One")
        self.assertEqual(ml.family("clean_cards", "script", URDU), "Gulzar", "The script accent is Latin only")
        self.assertEqual(ml.family("clean_cards", "headline", URDU), "Gulzar")

    def test_a_missing_font_falls_back_to_the_roles_stand_in(self):
        from PySide6.QtGui import QFontDatabase
        with mock.patch.object(fonts, "FONTS_DIR", Path(tempfile.gettempdir()) / "cutroom-no-fonts-here"), \
                mock.patch.object(QFontDatabase, "hasFamily", staticmethod(lambda family: False)):
            self.assertEqual(ml.family("clean_cards", "headline"), "Noto Sans")
            graphic = ml.text_graphic("clean_cards", "headline", "Biggest", (0, 0, 400, 100))
        self.assertEqual((graphic["font_family"], graphic["bold"]), ("Noto Sans", True), "A heavy stand-in")

    @with_look_fonts
    def test_text_roles_set_caps_spacing_and_thick_nastaliq(self):
        frame = (1080, 1920)
        headline = ml.text_graphic("clean_cards", "headline", "The biggest", (10, 20, 800, 200), color="headline",
                                   frame=frame)
        self.assertEqual((headline["text"], headline["font_family"], headline["color"]),
                         ("THE BIGGEST", "Anton", "#1b4f7a"))
        self.assertAlmostEqual(headline["font_size"], 0.13 * 1080, places=1)
        section = ml.text_graphic("clean_cards", "section", "Clean", (0, 0, 900, 120), frame=frame)
        self.assertGreater(section["letter_spacing"], 0.1 * section["font_size"], "Wide spaced section words")
        urdu = ml.text_graphic("clean_cards", "headline", URDU, (0, 0, 900, 260), color="paper", frame=frame)
        self.assertEqual((urdu["text"], urdu["font_family"]), (URDU, "Gulzar"))
        self.assertGreaterEqual(urdu["stroke_width"], 2.0, "Nastaliq is thickened (OWNER_REQUESTS 100)")
        self.assertEqual(urdu["stroke_color"], urdu["color"])
        validate_graphic(graphic_from_dict(urdu))
        with self.assertRaisesRegex(ValueError, "palette role"):
            ml.text_graphic("clean_cards", "body", "x", (0, 0, 10, 10), color="sky")


class ShapeTests(unittest.TestCase):
    def test_a_card_is_a_rounded_path_with_a_soft_shadow(self):
        graphic = ml.card("clean_cards", (90, 260, 900, 1400), color="cream", frame=(1080, 1920))
        validate_graphic(graphic_from_dict(graphic))
        self.assertEqual((graphic["kind"], graphic["color"], len(graphic["path_points"])), ("path", "#fdf7e9", 8))
        radius = graphic["path_points"][0][0] * 900
        self.assertAlmostEqual(radius, 0.022 * 1080, places=1)
        shadow = ml.shadow("clean_cards", (1080, 1920))
        ranges = EFFECT_SPECS["drop_shadow"]["ranges"]
        for key, value in shadow.items():
            low, high = ranges[key]
            self.assertTrue(low <= value <= high, key)
        self.assertLess(shadow["opacity"], 0.5, "A soft shadow")

    def test_the_hand_drawn_ellipse_circles_a_word_a_little_more_than_once(self):
        word = (300, 800, 400, 120)
        ring = ml.hand_ellipse("clean_cards", word, frame=(1080, 1920))
        validate_graphic(graphic_from_dict(ring))
        self.assertEqual((ring["kind"], ring["path_closed"], ring["fill_enabled"]), ("path", False, False))
        self.assertEqual(ring["stroke_color"], ml.CLEAN_CARDS.palette["ring"])
        self.assertLess(ring["x"], word[0])
        self.assertGreater(ring["x"] + ring["width"], word[0] + word[2], "The ring is wider than the word")
        nodes = ring["path_points"]
        angles = [math.atan2(node[1] - 0.5, node[0] - 0.5) for node in nodes]
        swept = sum((b - a) % (2 * math.pi) for a, b in zip(angles, angles[1:]))
        self.assertGreater(swept, 2 * math.pi, "More than one turn: the end passes its start")
        self.assertLess(swept, 2.5 * math.pi)
        reach = [math.hypot(node[0] - 0.5, node[1] - 0.5) for node in nodes]
        self.assertGreater(reach[-1], reach[0], "The pen ends outside where it started")
        self.assertTrue(all(-0.02 <= value <= 1.02 for node in nodes for value in node[:2]), "Inside its box")
        self.assertEqual(ml.ellipse_nodes(3), ml.ellipse_nodes(3))
        self.assertNotEqual(ml.ellipse_nodes(3), ml.ellipse_nodes(4))

    def test_the_marker_box_sits_behind_the_whole_word(self):
        word = (300, 800, 400, 120)
        box = ml.marker_box("clean_cards", word)
        self.assertEqual((box["kind"], box["color"]), ("rectangle", "#f29a9f"))
        self.assertLess(box["x"], word[0])
        self.assertGreater(box["x"] + box["width"], word[0] + word[2])
        self.assertTrue(word[1] < box["y"] < word[1] + word[3], "Lower than the full line, as a marker pen draws")
        line = ml.line("clean_cards", (100, 500, 600, 0), color="accent", frame=(1080, 1920))
        self.assertEqual((line["width"], line["color"]), (600, "#fb0000"))
        self.assertLess(line["height"], 8, "Thin line weights")

    def test_words_on_a_card_take_the_colour_that_reads(self):
        for card in ("paper", "cream"):
            self.assertEqual(ml.on("clean_cards", card), ml.CLEAN_CARDS.palette["ink"])
        for card in ("navy", "stage"):
            self.assertEqual(ml.on("clean_cards", card), ml.CLEAN_CARDS.palette["text"])
        for card in ("paper", "cream", "navy", "stage"):
            colour = ml.on("clean_cards", card)
            self.assertGreaterEqual(ml.contrast(colour, ml.CLEAN_CARDS.palette[card]), 4.5, card)


class BrandKitTests(unittest.TestCase):
    def test_an_untouched_kit_changes_nothing(self):
        self.assertIs(ml.resolve("clean_cards", brand_kit.new_kit("Channel")), ml.CLEAN_CARDS)
        self.assertIs(ml.resolve("clean_cards", None), ml.CLEAN_CARDS)

    def test_what_the_kit_owner_chose_replaces_the_matching_roles_only(self):
        kit = brand_kit.new_kit("Channel")
        kit["colors"]["accent"] = "#00AA55"
        kit["colors"]["background"] = "#222222"
        kit["fonts"]["heading"]["family"] = "Georgia"
        look = ml.resolve("clean_cards", kit)
        self.assertEqual((look.palette["accent"], look.palette["stage"]), ("#00aa55", "#222222"))
        self.assertEqual(look.palette["paper"], ml.CLEAN_CARDS.palette["paper"])
        self.assertEqual(look.type["headline"].family, "Georgia")
        for role in ("script", "section", "urdu", "body"):
            self.assertEqual(look.type[role], ml.CLEAN_CARDS.type[role], role)
        self.assertEqual(look.brand, {"accent": "accent", "stage": "background", "font:headline": "heading"})
        self.assertEqual(ml.CLEAN_CARDS.palette["accent"], "#fb0000", "The look itself is not changed")

    def test_the_look_is_a_valid_brand_kit_for_kit_based_styling(self):
        kit = brand_kit.validate(ml.as_brand_kit("clean_cards"))
        self.assertEqual(kit["colors"]["accent"], "#fb0000")
        self.assertEqual(kit["colors"]["background"], "#106276")
        template = template_format.EXAMPLES[0]
        bound = template_format.bind_brand_kit(template, template_format.defaults(template), kit)
        self.assertEqual(bound, {**template_format.defaults(template), **ml.template_values(template, "clean_cards")})


class GeneratorTests(unittest.TestCase):
    def words(self, editor, clip_id):
        from composition_data import checked_project
        inner = checked_project(editor.project.source(editor.project.clip(clip_id).source_id).graphic.composition)
        return [source.graphic for source in inner.sources if source.name.startswith("Word ")]

    @with_look_fonts
    def test_kinetic_type_takes_the_look(self):
        editor, _refs = basic()
        plain = editor.insert_kinetic_type("Small steps every day", duration_ms=3000, start_ms=1000)
        styled = editor.insert_kinetic_type("Small steps every day", duration_ms=3000, start_ms=5000,
                                            look="Clean Cards")
        before, after = self.words(editor, plain), self.words(editor, styled)
        self.assertEqual({g.font_family for g in before}, {"Segoe UI"}, "Without a look nothing changes")
        self.assertEqual({g.font_family for g in after}, {"Anton"})
        self.assertEqual({g.color for g in after}, {"#ffffff"})
        self.assertNotEqual([g.width for g in before], [g.width for g in after], "Measured in the look's font")
        record = editor.project.source(editor.project.clip(styled).source_id).graphic.template
        template = editor.template_store.get(record["id"])
        self.assertEqual(template["generator"]["look"], "clean_cards")
        self.assertTrue(template["name"].endswith("- Clean Cards"))
        urdu = editor.insert_kinetic_type(URDU, duration_ms=3000, start_ms=9000, look="clean_cards")
        self.assertEqual({g.font_family for g in self.words(editor, urdu)}, {"Gulzar"})
        with self.assertRaisesRegex(ValueError, "Unknown motion look"):
            editor.insert_kinetic_type("Words", look="Neon")

    def test_charts_take_the_look_and_a_kit_keeps_its_own_choices(self):
        editor, _refs = basic()
        clip = editor.insert_chart("bar", ["Fajr", "Isha"], [10, 20], look="clean_cards")
        values = editor.project.source(editor.project.clip(clip).source_id).graphic.template["values"]
        self.assertEqual(values["accent"], "#fb0000")
        kit = brand_kit.new_kit("Channel")
        kit["colors"]["accent"] = "#00aa55"
        with mock.patch.object(Editor, "_template_kit", staticmethod(lambda store, project: kit)):
            branded = editor.insert_chart("bar", ["Fajr", "Isha"], [10, 30], look="clean_cards")
        values = editor.project.source(editor.project.clip(branded).source_id).graphic.template["values"]
        self.assertEqual(values["accent"], "#00aa55", "The Brand Kit's own accent wins over the look's")
        self.assertEqual(values["text_color"], "#ffffff")

    def test_a_template_in_the_look_keeps_arabic_and_gets_a_new_id(self):
        import kinetic_type
        template = kinetic_type.kinetic_template("Every word", aspect="9:16")
        styled = ml.styled_template(template, "clean_cards")
        self.assertNotEqual(styled["id"], template["id"])
        self.assertEqual(ml.styled_template(template, "clean_cards")["id"], styled["id"])
        font = next(p for p in template["parameters"] if p["kind"] == "font")
        arabic = {**template, "parameters": [{**font, "default": "Amiri Quran"}]}
        self.assertNotIn(font["key"], ml.template_values(arabic, "clean_cards"), "The Quran font is never replaced")


class TitleTests(unittest.TestCase):
    @with_look_fonts
    def test_a_starter_lower_third_in_the_look(self):
        editor, _refs = basic()
        payload = ml.style_title(starter_title(editor.project, "Lower Third"), "clean_cards",
                                 ml.TITLE_CARDS["Lower Third"])
        validate_title("motion_title", payload)
        data = payload["project"]
        graphics = {source["name"]: source["graphic"] for source in data["sources"]}
        self.assertEqual(graphics["Card"]["color"], "#fdf7e9")
        self.assertEqual((graphics["Editable text"]["color"], graphics["Editable text"]["font_family"]),
                         (ml.CLEAN_CARDS.palette["ink"], "Anton"))
        card_source = next(s["id"] for s in data["sources"] if s["name"] == "Card")
        card_clip = next(c for c in data["clips"] if c["source_id"] == card_source)
        self.assertEqual([e["kind"] for e in card_clip["effects"]], ["drop_shadow"])
        again = ml.style_title(payload, "clean_cards", "cream")
        self.assertEqual(again["project"]["clips"], data["clips"], "One shadow, not two")
        clip_id = editor.insert_motion_title(payload, 1000)
        self.assertTrue(editor.project.clip(clip_id))


def _rgb(colour: str) -> tuple[float, float, float]:
    return tuple(int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))


def _saturation(colour: str) -> float:
    high, low = max(_rgb(colour)), min(_rgb(colour))
    return 0.0 if high == low else (high - low) / (1 - abs(high + low - 1))


def _lightness(colour: str) -> float:
    return (max(_rgb(colour)) + min(_rgb(colour))) / 2


if __name__ == "__main__":
    unittest.main()
