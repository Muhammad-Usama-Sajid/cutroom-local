"""The caption style library and the caption fixes of 18 Nov 2026 (the owner: "caption options are very few and very
basic, they need improving, and sometimes they do not work properly").

Fixes: a restyle from an English caption no longer turns an Urdu caption's Nastaliq into Segoe UI's Naskh letters,
and Urdu words in any Latin font are drawn in Noto Nastaliq Urdu; a caption moved off a face keeps its place in a
restyle; a caption box grows to hold all its lines. New: caption_styles.STYLES (15 named looks, each rendered for
English and Urdu), captions.apply_style (word cards that follow the spoken words, one key word about every 4 s,
the way in and out), captions.styles, the renderer's box per line / per word, soft shadow and glow, outline outside
the letters, capitals, key-word gradient and glow, a big key word on its own line, the "box" spoken-word style, and
the Captions panel's Style... dialog."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import caption_styles
import captions_panel
import command_catalog
import command_layer
from effects import Graphic, validate_graphic
import fonts
import graphics_renderer
from graphics_renderer import highlight_graphic, render_image, text_document, word_boxes, word_windows
import media_engine as engine
from motion_templates import default_caption
from project import Clip, Editor, Project

command_catalog.install_commands()

ENGLISH = "This is the real secret of 1000 editors"
ENGLISH_WORDS = [(0, 250, "This"), (250, 500, "is"), (500, 750, "the"), (750, 1100, "real"), (1100, 1500, "secret"),
                 (1500, 1700, "of"), (1700, 2100, "1000"), (2100, 2600, "editors")]
URDU = "یہ اصل راز ہے میرے بھائی"
URDU_WORDS = [(3000, 3400, "یہ"), (3400, 3800, "اصل"), (3800, 4200, "راز"), (4200, 4500, "ہے"), (4500, 4800, "میرے"),
              (4800, 5200, "بھائی")]


def opaque_pixels(image: QImage, box=None) -> int:
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    left, top, right, bottom = box or (0, 0, image.width(), image.height())
    count = 0
    for y in range(max(0, int(top)), min(image.height(), int(bottom))):
        for x in range(max(0, int(left)), min(image.width(), int(right))):
            if image.pixelColor(x, y).alpha() > 128:
                count += 1
    return count


def colour_pixels(image: QImage, colour: str, box=None, tolerance: int = 40) -> int:
    from PySide6.QtGui import QColor
    want = QColor(colour)
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    left, top, right, bottom = box or (0, 0, image.width(), image.height())
    count = 0
    for y in range(max(0, int(top)), min(image.height(), int(bottom))):
        for x in range(max(0, int(left)), min(image.width(), int(right))):
            pixel = image.pixelColor(x, y)
            if pixel.alpha() > 200 and max(abs(pixel.red() - want.red()), abs(pixel.green() - want.green()),
                                           abs(pixel.blue() - want.blue())) <= tolerance:
                count += 1
    return count


class _Fonts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fonts_before = fonts.state()
        fonts.register()

    @classmethod
    def tearDownClass(cls):
        fonts.restore(cls.fonts_before)

    def editor(self, width=1080, height=1920, cues=None):
        project = Project.new()
        project.width, project.height, project.fps = width, height, 30
        editor = Editor(project)
        cues = cues if cues is not None else [(0, 2600, ENGLISH, ENGLISH_WORDS), (3000, 5200, URDU, URDU_WORDS)]
        self.created = editor.insert_caption_template(default_caption(editor.project), cues)
        return editor

    @staticmethod
    def captions(editor):
        """[(clip, graphic)] of every caption, in time order."""
        tracks = {track.id for track in editor.project.tracks if track.name.casefold().startswith("caption")}
        clips = sorted((clip for clip in editor.project.clips if clip.track_id in tracks),
                       key=lambda clip: (clip.start_ms, clip.track_id))
        return [(clip, editor.project.source(clip.source_id).graphic) for clip in clips]


class RestyleFixTests(_Fonts):
    """captions.restyle broke Urdu captions and moved captions placed off a face."""

    def test_a_restyle_from_an_english_caption_keeps_the_urdu_caption_in_nastaliq(self):
        editor = self.editor()
        english, urdu = self.created
        self.assertEqual(editor.project.source(editor.project.clip(urdu).source_id).graphic.font_family,
                         fonts.URDU_FONT)
        look = editor.project.source(editor.project.clip(english).source_id).graphic
        look.font_family, look.color = "Anton", "#ffd000"
        editor.update_graphic(english, look)
        editor.restyle_captions(english)
        graphic = editor.project.source(editor.project.clip(urdu).source_id).graphic
        self.assertEqual(graphic.font_family, fonts.URDU_FONT, "Urdu keeps a Nastaliq (before: Anton / Segoe UI)")
        self.assertEqual(graphic.color, "#ffd000", "It took the rest of the look")
        # And the other way: an English caption does not take the Nastaliq of an Urdu look.
        editor.restyle_captions(urdu)
        graphic = editor.project.source(editor.project.clip(english).source_id).graphic
        self.assertNotIn(graphic.font_family, (fonts.URDU_FONT, fonts.NASTALIQ_FONT))

    def test_a_caption_moved_on_its_own_keeps_its_place_and_the_others_follow(self):
        cues = [(n * 1000, n * 1000 + 900, f"Line number {n}") for n in range(4)]
        editor = self.editor(cues=cues)
        ids = self.created
        moved = editor.project.source(editor.project.clip(ids[2]).source_id).graphic
        usual_y = moved.y
        moved.y = usual_y - 400  # Off the speaker's face (Auto Edit's _captions_off_faces does this).
        editor.update_graphic(ids[2], moved)
        model = editor.project.source(editor.project.clip(ids[0]).source_id).graphic
        model.y, model.color = usual_y + 60, "#00ff00"
        editor.update_graphic(ids[0], model)
        editor.restyle_captions(ids[0])
        places = [editor.project.source(editor.project.clip(i).source_id).graphic.y for i in ids]
        self.assertEqual(places[2], usual_y - 400, "The caption moved off the face stays there")
        self.assertEqual((places[1], places[3]), (usual_y + 60, usual_y + 60), "The others take the new place")


    def test_a_line_kept_off_a_face_still_ends_above_the_shorts_buttons(self):
        # The proof run of 1 Dec 2026 (IMG_7232): lines moved off the face sat as low as the buttons allow; Clean
        # Nastaliq made their box 562 px tall, they reached into the buttons, and the rule refused the style for
        # every caption. The kept line now fits under its own place (a smaller font), never on the face.
        line = "آج میں ایک بہت عجیب"
        cues = [(n * 1500, n * 1500 + 1400, line, [(n * 1500 + 280 * i, n * 1500 + 280 * (i + 1), word)
                                                   for i, word in enumerate(line.split())]) for n in range(4)]
        editor = self.editor(cues=cues)
        ids = self.created
        for number, clip_id in enumerate(ids):  # As in IMG_7232: the track at 1075.2, one line as low as allowed.
            graphic = editor.project.source(editor.project.clip(clip_id).source_id).graphic
            graphic.y = 0.8 * 1920 - graphic.height - 1 if number == 1 else 1075.2
            editor.update_graphic(clip_id, graphic)
        place_y = 0.8 * 1920 - editor.project.source(editor.project.clip(ids[1]).source_id).graphic.height - 1
        editor.apply_caption_style("clean_nastaliq")
        import rules_engine
        from types import SimpleNamespace
        spec = next(rule for rule in rules_engine.STARTER if rule["id"] == "starter.shorts.safe_zones")
        rule = SimpleNamespace(id=spec["id"], action=spec["action"], kind=spec["kind"])
        self.assertEqual([finding.text for finding in rules_engine._check_safe_zones(editor.project, rule, {})],
                         [], "no caption in the platform's button area")
        kept = next(graphic for clip, graphic in self.captions(editor) if clip.start_ms == 1500)
        other = next(graphic for clip, graphic in self.captions(editor) if clip.start_ms == 0)
        self.assertLessEqual(kept.y + kept.height, 0.78 * 1920 + 0.5)
        self.assertGreater(kept.y, place_y - 0.05 * 1920, "it stays near its own place, off the face")
        # One line a card (2 Dec 2026) is what makes it fit now; before, its two lines made the font smaller.
        self.assertLessEqual(kept.font_size, other.font_size, "it fits by a smaller font, never a bigger one")
        self.assertEqual(caption_styles.drawn_lines(kept), 1)


class ScriptFontTests(_Fonts):
    def test_urdu_words_in_a_latin_font_are_drawn_in_nastaliq(self):
        base = dict(text="یہ اصل راز ہے", x=20, y=20, width=600, height=200, font_size=60, alignment="center",
                    stroke_width=2.0)
        latin = render_image(Graphic(font_family="Segoe UI", **base), 640, 240)
        nastaliq = render_image(Graphic(font_family=fonts.URDU_FONT, **base), 640, 240)
        self.assertEqual(latin, nastaliq, "The same Nastaliq letters, not a Naskh fall-back")
        self.assertEqual(graphics_renderer.urdu_runs(Graphic(font_family=fonts.URDU_FONT, **base), base["text"]), [])

    def test_a_two_language_line_keeps_english_in_its_font_and_urdu_in_nastaliq(self):
        graphic = Graphic(text="Sabr صبر patience", font_family="Anton", x=0, y=0, width=900, height=200,
                          font_size=60)
        runs = graphics_renderer.urdu_runs(graphic, graphic.text)
        self.assertEqual(runs, [], "One Arabic-script word in an English line is not Urdu by itself")
        graphic.text = "Sabr یعنی صبر patience"
        runs = graphics_renderer.urdu_runs(graphic, graphic.text)
        self.assertEqual([graphic.text[start:start + length] for start, length in runs], ["یعنی صبر"])
        document, _top = text_document(graphic)
        cursor = document.find("patience")
        self.assertEqual(cursor.charFormat().font().family(), "Anton")
        cursor = document.find("صبر")
        self.assertIn(fonts.URDU_FONT, cursor.charFormat().fontFamilies())


class RendererTests(_Fonts):
    def graphic(self, **values):
        base = dict(text="real secret", x=40, y=40, width=560, height=160, font_size=56, alignment="center",
                    font_family=fonts.ENGLISH_FONT, bold=True)
        base.update(values)
        graphic = Graphic(**base)
        validate_graphic(graphic)
        return graphic

    def test_the_soft_shadow_is_drawn_into_the_picture(self):
        plain = render_image(self.graphic(), 640, 240)
        shadowed = render_image(self.graphic(shadow_color="#000000", shadow_blur=14, shadow_dy=6,
                                             shadow_opacity=0.8), 640, 240)
        foot = max(y for y in range(240) for x in range(40, 600, 2) if plain.pixelColor(x, y).alpha() > 128)
        below = (40, foot + 3, 600, foot + 14)  # Under the letters: only the shadow reaches there.
        self.assertEqual(opaque_pixels(plain, below), 0)
        self.assertGreater(sum(1 for y in range(foot + 3, foot + 14) for x in range(40, 600, 4)
                               if shadowed.pixelColor(x, y).alpha() > 10), 30)
        self.assertEqual(highlight_graphic(self.graphic(shadow_color="#000000", shadow_blur=14)).shadow_color, "",
                         "The spoken word's picture has no second shadow")

    def test_an_outline_outside_keeps_the_letters_full_weight(self):
        centred = render_image(self.graphic(color="#ffffff", stroke_width=8, stroke_color="#000000"), 640, 240)
        outside = render_image(self.graphic(color="#ffffff", stroke_width=8, stroke_color="#000000",
                                            stroke_outside=True), 640, 240)
        self.assertGreater(colour_pixels(outside, "#ffffff"), colour_pixels(centred, "#ffffff") * 1.3)

    def test_capitals_are_drawn_without_changing_the_words(self):
        caps = self.graphic(all_caps=True)
        self.assertEqual(caps.text, "real secret")
        self.assertEqual(render_image(caps, 640, 240), render_image(self.graphic(text="REAL SECRET"), 640, 240))

    def test_a_box_per_line_hugs_the_words_and_the_old_box_fills_the_whole_box(self):
        lines = render_image(self.graphic(background="#202020", box_style="lines"), 640, 240)
        whole = render_image(self.graphic(background="#202020"), 640, 240)
        corner = (42, 42, 60, 60)  # Inside the graphic's box, far from the words.
        self.assertEqual(colour_pixels(lines, "#202020", corner, 4), 0)
        self.assertEqual(colour_pixels(whole, "#202020", corner, 4), 18 * 18)
        left, top, right, bottom = graphics_renderer.line_boxes(self.graphic())[0]
        self.assertGreater(colour_pixels(lines, "#202020", (left - 10, top, left - 2, bottom), 4), 10,
                           "The box reaches a little past the first letter")
        seethrough = render_image(self.graphic(background="#202020", box_style="lines", box_opacity=0.5), 640, 240)
        self.assertLess(seethrough.pixelColor(int(left - 6), int((top + bottom) / 2)).alpha(), 160)

    def test_a_big_key_word_sits_on_its_own_line_and_glows(self):
        graphic = self.graphic(text="the real secret", height=400, emphasis_words=["real"], emphasis_scale=1.8,
                               emphasis_color="#ff9a1f", emphasis_glow=20)
        self.assertEqual(graphics_renderer.laid_out_text(graphic), "the\u2028real\u2028secret")
        boxes = word_boxes(graphic)
        self.assertEqual(len(boxes), 3, "Every word keeps its box (the highlight and the times count them)")
        self.assertGreater(boxes[1][1], boxes[0][1], "The key word is under the lead-in word")
        self.assertGreater(boxes[2][1], boxes[1][1])
        small = self.graphic(text="the real secret", height=400, emphasis_words=["real"], emphasis_scale=1.2)
        self.assertEqual(graphics_renderer.laid_out_text(small), "the real secret")
        glowing = render_image(graphic, 640, 480)
        flat = render_image(self.graphic(text="the real secret", height=400, emphasis_words=["real"],
                                         emphasis_scale=1.8, emphasis_color="#ff9a1f"), 640, 480)
        left, top, right, bottom = boxes[1]
        ring = (left - 18, top, left - 2, bottom)  # Beside the key word: only its glow reaches there.
        self.assertEqual(opaque_pixels(flat, ring), 0)
        self.assertGreater(sum(1 for y in range(int(top), int(bottom)) for x in range(int(left) - 18, int(left) - 2)
                               if glowing.pixelColor(x, y).alpha() > 20), 20)

    def test_a_key_word_gradient_runs_from_the_accent_to_the_second_colour(self):
        graphic = self.graphic(text="real secret", emphasis_words=["secret"], emphasis_color="#ffb000",
                               emphasis_gradient="#0040ff", font_size=90, height=200)
        image = render_image(graphic, 640, 280)
        left, top, right, bottom = word_boxes(graphic)[1]
        upper = (left, top, right, top + (bottom - top) * 0.45)
        lower = (left, top + (bottom - top) * 0.55, right, bottom)

        def mean_blue(box):
            values = [image.pixelColor(x, y).blue() for y in range(int(box[1]), int(box[3]))
                      for x in range(int(box[0]), int(box[2])) if image.pixelColor(x, y).alpha() > 250]
            return sum(values) / max(1, len(values))
        self.assertGreater(mean_blue(lower), mean_blue(upper) + 40)

    def test_the_box_spoken_word_style_covers_the_word_even_while_it_pops(self):
        graphic = self.graphic(text="the active word", highlight_color="#7c4dff", highlight_style="box")
        plain_boxes, padded = word_boxes(graphic, padded=False), word_boxes(graphic)
        self.assertLess(padded[1][0], plain_boxes[1][0], "The spoken word's crop holds its whole box")
        lit = render_image(highlight_graphic(graphic), 640, 240)
        left, top, right, bottom = padded[1]
        middle_y = (top + bottom) / 2
        self.assertEqual(lit.pixelColor(int(left + 3), int(middle_y)).name(), "#7c4dff",
                         "The box fills the word's crop to its edge, so a popped copy hides the word under it")
        self.assertEqual(graphics_renderer.contrast_text("#ffe14d"), "#111111")
        self.assertEqual(graphics_renderer.contrast_text("#7c4dff"), "#ffffff")

    def test_urdu_boxes_hug_the_letters_not_the_tall_nastaliq_line(self):
        graphic = self.graphic(text="یہ اصل راز", font_family=fonts.URDU_FONT, background="#000000",
                               box_style="lines", height=300)
        (left, top, right, bottom), = graphics_renderer.line_boxes(graphic)
        ((box_top, box_bottom),) = graphics_renderer.line_ink(graphic).values()
        self.assertLess(box_bottom - box_top, (bottom - top) * 0.8, "Shorter than the Nastaliq line")
        self.assertGreater(box_bottom - box_top, graphic.font_size * 0.9)


class StyleLibraryTests(_Fonts):
    def test_a_balanced_caption_never_gets_narrower_than_its_longest_word(self):
        # Proof run 4 (2 Dec 2026): balance_lines narrowed "seriously you will" to 390 px and "clients that want"
        # (a big key word) to 493 px - the words ran past the box and the frame cut "seriously" and "clients".
        project = Project.new()
        project.width, project.height = 1080, 1920
        for text, key in (("seriously you will", []), ("clients that want", ["clients"])):
            with self.subTest(text=text):
                spec = caption_styles.resolve("word_pop")
                base = caption_styles.style_graphic(spec, project, text)
                base.emphasis_words = key   # The caption's own key word, kept when it is styled again.
                graphic = caption_styles.style_graphic(spec, project, text, base=base)
                self.assertEqual(graphic.emphasis_words, key)
                document, _top = text_document(graphic)
                document.size()
                widest, block = 0.0, document.begin()
                while block.isValid():  # The widest line as Qt draws it.
                    layout = block.layout()
                    widest = max([widest] + [layout.lineAt(number).naturalTextWidth()
                                             for number in range(layout.lineCount())])
                    block = block.next()
                self.assertLessEqual(widest, graphic.width + 1.0, (text, widest, graphic.width))
                self.assertGreaterEqual(graphic.x, 0)
                self.assertLessEqual(graphic.x + graphic.width, project.width)

    def test_english_words_use_the_bundled_heavy_caption_font_and_qt_draws_it(self):
        # The owner's 4/10 of 2 Dec 2026 named "the captions' appearance": the plain Noto Sans of every style that
        # names no font gave way to the heavy, clean sans of his training Shorts (Montserrat, shipped with Cutroom).
        self.assertTrue(fonts.font_files(family=fonts.CAPTION_FONT), "The caption font ships with Cutroom")
        project = Project.new()
        project.width, project.height = 1080, 1920
        plain = [style_id for style_id, style in caption_styles.STYLES.items()
                 if style["font"] not in ("Anton", "Krona One") and style_id not in ("clean_nastaliq",)]
        self.assertGreaterEqual(len(plain), 10)
        for style_id in plain:
            with self.subTest(style=style_id):
                graphic = caption_styles.style_graphic(caption_styles.resolve(style_id), project, "real secret")
                self.assertEqual(graphic.font_family, fonts.CAPTION_FONT)
                urdu = caption_styles.style_graphic(caption_styles.resolve(style_id), project, URDU)
                self.assertIn(urdu.font_family, (fonts.URDU_FONT, fonts.NASTALIQ_FONT), "Urdu keeps its Nastaliq")
        document, _top = text_document(graphic)
        self.assertEqual(document.find("real").charFormat().font().family(), fonts.CAPTION_FONT,
                         "Qt has the font: the caption is drawn in it, not in a fallback")
        self.assertGreaterEqual(caption_styles.STYLES["word_pop"]["size"], 0.045,
                                "Big enough to read on a phone (86 px on a Short), small enough for one line")

    def test_at_least_twelve_named_styles_each_rendered_for_english_and_urdu(self):
        self.assertGreaterEqual(len(caption_styles.STYLES), 12)
        for style_id, style in caption_styles.STYLES.items():
            self.assertTrue(style["name"] and style["summary"] and style["tags"], style_id)
            with self.subTest(style=style_id):
                for language in ("en", "ur"):
                    image = caption_styles.preview_image(style_id, language, 270, 480, backdrop=False)
                    self.assertGreater(opaque_pixels(image), 150, (style_id, language))
                    for graphic, _lit in caption_styles.preview_graphics(style_id, language, 270, 480):
                        if language == "ur" or style_id == "urdu_english":
                            if fonts.is_urdu(graphic.text):
                                self.assertIn(graphic.font_family, (fonts.URDU_FONT, fonts.NASTALIQ_FONT))

    def test_urdu_cards_run_right_to_left(self):
        for style_id in caption_styles.STYLES:
            with self.subTest(style=style_id):
                graphic, _lit = caption_styles.preview_graphics(style_id, "ur", 1080, 1920)[0]
                if len(graphic.text.split()) < 2 or graphic.emphasis_words:
                    continue  # A key word on its own line stacks the words instead.
                boxes = word_boxes(graphic)
                self.assertGreater(boxes[0][0], boxes[-1][0], "The first Urdu word is on the right")

    def test_the_catalog_lists_every_style(self):
        spec = command_layer.get("captions.apply_style")
        style = next(param for param in spec.params if param.name == "style")
        self.assertEqual(tuple(style.choices), tuple(caption_styles.STYLES))
        for style_id in caption_styles.STYLES:
            self.assertIn(style_id, spec.description)
        listed = command_layer.run(self.editor(), "captions.styles", {})
        self.assertEqual([item["id"] for item in listed], list(caption_styles.STYLES))

    def test_the_owner_s_words_pick_a_style(self):
        for words, expected in (("bold caps like hormozi", "bold_caps"), ("a calm bayan", "calm_bayan"),
                                ("karaoke", "karaoke"), ("Urdu and English both", "urdu_english"),
                                ("neon", "neon_glow"), ("an elegant serif key word", "serif_accent"),
                                ("typewriter", "typewriter"), ("xyz", caption_styles.DEFAULT_STYLE)):
            self.assertEqual(caption_styles.style_for_words(words), expected, words)

    def test_options_are_checked(self):
        spec = caption_styles.resolve("word_pop", {"size": 0.06, "box": "lines", "box_color": "#202020",
                                                   "highlight": True, "position": "upper", "words": 2})
        self.assertEqual((spec["size"], spec["box"]["style"], spec["box"]["color"], spec["position"], spec["words"]),
                         (0.06, "lines", "#202020", "upper", 2))
        self.assertTrue(spec["highlight"])
        for bad in ({"size": 1}, {"box": "round"}, {"words": 9}, {"color": "red"}, {"wobble": 1}, {"shadow": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                caption_styles.resolve("word_pop", bad)
        with self.assertRaisesRegex(ValueError, "word_pop"):
            caption_styles.get("fancy")

    def test_payload_is_a_caption_template_in_the_style(self):
        editor = self.editor()
        payload = caption_styles.payload("bold_caps", editor.project)
        made = editor.insert_caption_template(payload, [(9000, 10000, "Hello there")])
        graphic = editor.project.source(editor.project.clip(made[0]).source_id).graphic
        self.assertEqual((graphic.font_family, graphic.all_caps, graphic.caption_style), ("Anton", True, "bold_caps"))


class ApplyStyleTests(_Fonts):
    def test_word_cards_follow_the_spoken_words_and_the_highlight_follows_them(self):
        editor = self.editor()
        before = editor.project.to_dict()
        count = command_layer.run(editor, "captions.apply_style", {"style": "karaoke"})
        captions = self.captions(editor)
        self.assertEqual(count, len(captions))
        texts = [graphic.text for _clip, graphic in captions]
        self.assertEqual(" ".join(text for text in texts if not fonts.is_urdu(text)), ENGLISH)
        self.assertTrue(all(len(text.split()) <= 4 for text in texts), texts)
        spoken = {word: start for start, _end, word in ENGLISH_WORDS + URDU_WORDS}
        for clip, graphic in captions:
            first = graphic.text.split()[0]
            if clip.start_ms not in (0, 3000):  # The first card of each line starts where the line starts.
                self.assertEqual(clip.start_ms, spoken[first], graphic.text)
            self.assertEqual(graphic.highlight_color, "#ffd54a")
            windows = word_windows(graphic, clip.duration_ms)
            for (start, _end), word in zip(windows, graphic.text.split()):
                self.assertEqual(clip.start_ms + start, max(clip.start_ms, spoken[word]), word)
        urdu = [graphic for _clip, graphic in captions if fonts.is_urdu(graphic.text)]
        self.assertTrue(urdu and all(graphic.font_family == fonts.URDU_FONT for graphic in urdu))
        self.assertTrue(all(graphic.caption_style == "karaoke" for _clip, graphic in captions))
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before, "One undo puts the captions back")

    def test_one_key_word_about_every_four_seconds_numbers_first(self):
        cues, words = [], []
        sentence = "We trained 1000 editors and every Editor learned"
        for line in range(4):
            base = line * 2000
            timed = [(base + n * 220, base + n * 220 + 200, word) for n, word in enumerate(sentence.split())]
            cues.append((base, base + 1900, sentence, timed))
        editor = self.editor(cues=cues)
        editor.apply_caption_style("word_pop")
        marked = [(clip.start_ms, graphic.emphasis_words) for clip, graphic in self.captions(editor)
                  if graphic.emphasis_words]
        self.assertTrue(marked)
        starts = [start for start, _words in marked]
        self.assertTrue(all(b - a >= caption_styles.KEY_WORD_EVERY_MS for a, b in zip(starts, starts[1:])), starts)
        self.assertEqual(marked[0][1], ["1000"], "A number is the strongest key word")
        self.assertTrue(all(len(words) == 1 for _start, words in marked))

    def test_every_word_card_is_one_line_with_its_key_word_in_it(self):
        # The owner on proof run 4 (2 Dec 2026): "almost all captions come in 2 lines". IMG_7188's "video editor
        # make" was three lines (a big key word on its own line) and "watching tutorials?" two.
        sentence = "How can a video editor make money without wasting his life watching tutorials?"
        timed = [(n * 330, n * 330 + 300, word) for n, word in enumerate(sentence.split())]
        cues = [(0, 330 * len(timed), sentence, timed)]
        for style in ("word_pop", "serif_accent", "gold_caps"):
            with self.subTest(style=style):
                editor = self.editor(cues=cues)
                editor.apply_caption_style(style)
                captions = self.captions(editor)
                self.assertEqual(" ".join(graphic.text for _clip, graphic in captions), sentence,
                                 "every word, in order")
                self.assertTrue(any(graphic.emphasis_words for _clip, graphic in captions), "a key word is marked")
                for clip, graphic in captions:
                    self.assertEqual(caption_styles.drawn_lines(graphic), 1, (graphic.text, graphic.emphasis_words,
                                                                              graphic.emphasis_scale))
                    self.assertGreaterEqual(clip.duration_ms, caption_styles.SPLIT_SHORTEST_MS, graphic.text)
                    first = graphic.text.split()[0]
                    spoken = next(start for start, _end, word in timed if word == first)
                    self.assertLessEqual(abs(clip.start_ms - spoken), 1, "a card starts when its first word is said")

    def test_no_key_word_over_recitation(self):
        editor = self.editor()
        video = next(track.id for track in editor.project.tracks if track.kind == "Video")
        from project import Source
        recording = Source("rec", "C:/nowhere.mp4", "talk", "Video", 10000, True, True, 1080, 1920)
        recording.protected_ranges = [[0, 10000]]
        editor.project.sources.append(recording)
        editor.project.clips.append(Clip("talk", "rec", video, 0, 0, 10000))
        editor.apply_caption_style("word_pop")
        self.assertTrue(all(not graphic.emphasis_words for _clip, graphic in self.captions(editor)))

    def test_options_reach_the_captions_and_motion_is_set(self):
        editor = self.editor()
        editor.apply_caption_style("word_pop", options={"color": "#ffeeaa", "position": "upper", "enter": "pop",
                                                        "exit": "fade", "box": "lines", "box_color": "#112233"})
        clip, graphic = self.captions(editor)[0]
        self.assertEqual((graphic.color, graphic.background, graphic.box_style), ("#ffeeaa", "#112233", "lines"))
        self.assertLess(graphic.y + graphic.height / 2, editor.project.height * 0.35, "The upper place")
        kinds = sorted(effect.kind for effect in clip.effects)
        self.assertEqual(kinds, ["fade", "transform"])
        fade = next(effect for effect in clip.effects if effect.kind == "fade")
        self.assertEqual(fade.params["end_ms"], clip.duration_ms)
        pop = next(effect for effect in clip.effects if effect.kind == "transform")
        self.assertEqual([key.value for key in pop.keyframes["scale"]], [0.85, 1.0])
        # Styling again replaces the motion instead of adding more.
        editor.apply_caption_style("clean_white")
        clip, graphic = self.captions(editor)[0]
        self.assertEqual([effect.kind for effect in clip.effects], ["fade"])

    def test_a_long_line_gets_a_box_tall_enough(self):
        editor = self.editor(cues=[(0, 4000, "This is a much longer line that will surely wrap onto three lines "
                                              "in a vertical video at this size")])
        editor.apply_caption_style("calm_bayan")
        (_clip, graphic), = self.captions(editor)
        document, _top = text_document(graphic)
        self.assertLessEqual(document.size().height(), graphic.height, "Every line fits (none is cut off)")
        self.assertLessEqual(graphic.y + graphic.height, editor.project.height * 0.79, "Above the buttons")

    def test_urdu_over_english_puts_the_urdu_track_on_top(self):
        editor = self.editor(cues=[(0, 2000, "یہ اصل راز ہے"), (2000, 4000, "صبر بہت اہم ہے")])
        english = editor.insert_caption_template(default_caption(editor.project),
                                                 [(0, 2000, "This is the real secret"), (2000, 4000, "Patience")])
        editor.rename_track(editor.project.clip(english[0]).track_id, "Captions (English)")
        editor.apply_caption_style("urdu_english")
        by_track = {}
        for clip, graphic in self.captions(editor):
            by_track.setdefault(fonts.is_urdu(graphic.text), []).append(graphic)
        urdu_y = max(graphic.y for graphic in by_track[True])
        english_y = min(graphic.y for graphic in by_track[False])
        self.assertLess(urdu_y, english_y)
        self.assertLess(by_track[False][0].font_size, by_track[True][0].font_size)

    def test_refusals(self):
        editor = self.editor()
        with self.assertRaisesRegex(ValueError, "Unknown caption style"):
            editor.apply_caption_style("glitter")
        editor.set_track_state(editor.project.clip(self.created[0]).track_id, locked=True)
        with self.assertRaisesRegex(ValueError, "locked"):
            editor.apply_caption_style("word_pop")
        empty = Editor(Project.new())
        with self.assertRaisesRegex(ValueError, "no captions"):
            empty.apply_caption_style("word_pop")


class PanelStyleTests(_Fonts):
    def test_the_style_dialog_offers_every_style_and_sends_only_the_changed_options(self):
        dialog = captions_panel.CaptionStyleDialog(language="ur", current="karaoke")
        try:
            self.assertEqual(dialog.gallery.count(), len(caption_styles.STYLES))
            self.assertEqual(dialog.style_id(), "karaoke")
            self.assertEqual(dialog.choice(), {"style": "karaoke", "options": {}})
            dialog.size_box.setValue(6.0)
            dialog.caps_box.setChecked(True)
            dialog.box_combo.setCurrentIndex(dialog.box_combo.findData("lines"))
            dialog.place_combo.setCurrentIndex(dialog.place_combo.findData("upper"))
            self.assertEqual(dialog.choice(), {"style": "karaoke", "options": {
                "size": 0.06, "box": "lines", "position": "upper", "all_caps": True}})
            dialog.select_style("calm_bayan")
            self.assertEqual(dialog.choice(), {"style": "calm_bayan", "options": {}})
            dialog.fill_previews()
            self.assertFalse(dialog.gallery.item(0).icon().isNull())
        finally:
            dialog.deleteLater()

    def test_the_panel_asks_for_one_apply_style_command(self):
        editor = self.editor()
        panel = captions_panel.CaptionsPanel()
        sent = []
        panel.commandRequested.connect(lambda command_id, args: sent.append((command_id, args)))
        try:
            panel.set_context(editor.project, 0, editor.project.fps)
            self.assertTrue(panel.send_style({"style": "bold_caps", "options": {"words": 2}}))
            self.assertEqual(sent, [("captions.apply_style", {"style": "bold_caps", "options": {"words": 2}})])
            command_layer.run(editor, *sent[0])
            panel.set_context(editor.project, 0, editor.project.fps)
            self.assertIn("Bold Caps", panel.look_combo.itemText(panel.look_combo.count() - 1))
            panel.set_context(Editor(Project.new()).project, 0, 30)
            self.assertFalse(panel.send_style({"style": "bold_caps"}), "No captions: refused with a reason")
            self.assertEqual(len(sent), 1)
            self.assertEqual(panel.message(), captions_panel.NO_CAPTIONS_FOR_LOOK)
        finally:
            panel.deleteLater()


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ExportMatchesPreviewTests(_Fonts):
    def test_a_styled_caption_burns_into_the_export_as_the_paused_frame_shows_it(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-style-burn-") as folder:
            root = Path(folder)
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                            "color=c=0x404850:s=360x640:r=30:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            str(root / "talk.mp4")], check=True, capture_output=True, timeout=60,
                           **engine._process_options())
            editor = self.editor(360, 640, cues=[(0, 2900, "Pray five times every day for peace",
                                                  [(n * 400, n * 400 + 380, word) for n, word in
                                                   enumerate("Pray five times every day for peace".split())])])
            editor.project.sources.append(engine.probe_media(root / "talk.mp4"))
            video = next(track.id for track in editor.project.tracks if track.kind == "Video")
            editor.project.clips.append(Clip("bg", editor.project.sources[-1].id, video, 0, 0, 3000))
            editor.apply_caption_style("boxed_line")
            paused = QImage(str(engine.render_frame(editor.project, 1500, root / "paused.png")))
            output = engine.render_project(editor.project, root / "out.mp4")
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", "1.5", "-i", str(output),
                            "-frames:v", "1", str(root / "export.png")], check=True, capture_output=True,
                           timeout=60, **engine._process_options())
            exported = QImage(str(root / "export.png")).convertToFormat(QImage.Format.Format_RGB32)
            paused = paused.convertToFormat(QImage.Format.Format_RGB32)
            self.assertEqual((exported.width(), exported.height()), (paused.width(), paused.height()))
            differ = sum(1 for y in range(0, paused.height(), 2) for x in range(0, paused.width(), 2)
                         if max(abs(paused.pixelColor(x, y).red() - exported.pixelColor(x, y).red()),
                                abs(paused.pixelColor(x, y).green() - exported.pixelColor(x, y).green())) > 40)
            self.assertLess(differ, paused.width() * paused.height() // 4 // 100, "Under 1 % of pixels differ")
            box_colour = sum(1 for y in range(0, paused.height(), 2) for x in range(0, paused.width(), 2)
                             if paused.pixelColor(x, y).red() < 40)
            self.assertGreater(box_colour, 50, "The dark box is in the picture")


if __name__ == "__main__":
    unittest.main()
