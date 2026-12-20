"""The animation library (anim_library.py; OWNER_REQUESTS 117): every preset of graphic.insert_motion_overlay it
adds makes a valid plan in English and in Urdu, draws at its own place (Urdu layouts turn round), comes in within
200-400 ms and is gone at its end, is never placed over a protected part, checks its words, items, mode and value
in plain words, keeps the Islamic presets to Islamic videos; motion.anim_presets finds the right preset with its
knowledge card, and the command catalog offers every preset and mode."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import anim_library
import brain_knowledge
import command_catalog
import command_layer
import edit_brief
import fonts
import motion_assets
import motion_overlay
import motion_presets
import overlay_renderer
from project import Editor, Project

W, H, FPS = 540, 960, 30
DURATION = 3000
QUOTATION = "إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ"
_SAVED = []

# Each preset: English and Urdu arguments, and where its ink is centred (shares of the frame; None: not checked).
CASES = {
    "serif_keyword": ({"text": "and the *Reason* why I say"}, {"text": "اور *وجہ* یہ ہے"}, (0.5, 0.66)),
    "lower_third": ({"text": "Sarah Ahmed", "title": "Real estate agent"}, {"text": "مولانا احمد", "title": "خطیب"},
                    ("start", 0.8)),
    "quote_card": ({"text": "Discipline is choosing what you want most.", "title": "A teacher"},
                   {"text": "صبر کا پھل میٹھا ہوتا ہے", "title": "مولانا احمد"}, (0.5, 0.42)),
    "stat_card": ({"text": "155", "title": "Homes sold", "items": ["+24%"], "mode": "spark"},
                  {"text": "155", "title": "فروخت شدہ گھر", "items": ["+24%"]}, (0.5, 0.6)),
    "compare_bars": ({"items": ["Result: 154%", "Effort: 100%"], "title": "Before vs after"},
                     {"items": ["نتیجہ: 154%", "محنت: 100%"]}, (0.5, 0.66)),
    "bar_chart": ({"items": ["2023: 40", "2024: 90", "2025: 140"], "title": "Views"},
                  {"items": ["پہلا: 40", "دوسرا: 65"], "title": "ناظرین"}, (0.5, 0.5)),
    "line_chart": ({"title": "Growth", "text": "+320%"}, {"items": ["جنوری: 5", "فروری: 9", "مارچ: 20"]},
                   (0.5, 0.5)),
    "rating_stars": ({"value": 4.5, "title": "2,140 reviews"}, {"value": 4, "title": "جائزے"}, (0.5, 0.6)),
    "price_tag": ({"text": "$899", "items": ["$1,299"], "title": "Monitor"},
                  {"text": "Rs 8,999", "items": ["Rs 12,999"], "title": "مانیٹر"}, (0.5, 0.6)),
    "specs_card": ({"items": ["Beds: 3", "Baths: 2", "Size: 1,450 sq ft"]}, {"items": ["کمرے: 3", "باتھ: 2"]},
                   (0.5, 0.66)),
    "callout_pointer": ({"text": "Hand-stitched", "title": "Detail", "x": 0.4, "y": 0.5},
                        {"text": "ہاتھ کی سلائی", "x": 0.6, "y": 0.5}, None),
    "spotlight": ({"text": "Watch this", "x": 0.5, "y": 0.4}, {"text": "یہ دیکھیں", "x": 0.5, "y": 0.4}, None),
    "location_pin": ({"text": "Lahore", "title": "Pakistan", "x": 0.4, "y": 0.45},
                     {"text": "لاہور", "title": "پاکستان", "x": 0.6, "y": 0.45}, None),
    "quiz_card": ({"text": "Which builds wealth?", "items": ["Saving", "Investing"], "value": 2},
                  {"text": "سب سے بہتر عادت؟", "mode": "true_false", "value": 1}, (0.5, 0.55)),
    "pros_cons": ({"items": ["+ Fast", "+ Free", "- Windows only"]}, {"items": ["+ مفت", "- صرف ونڈوز"]},
                  (0.5, 0.6)),
    "news_banner": ({"text": "City opens three new parks", "mode": "live"}, {"text": "شہر میں نئے پارک"},
                    (0.5, 0.78)),
    "podcast_speaker": ({"text": "Omar Khan", "title": "Host"}, {"text": "عمر خان", "title": "میزبان"},
                        ("start", 0.8)),
    "follow_card": ({"text": "@cutroom.studio", "title": "New video every Friday"},
                    {"text": "@cutroom.studio", "title": "ہر جمعہ نئی ویڈیو"}, (0.5, 0.7)),
    "hadith_card": ({"text": "The best of you are best to their families.", "title": "Tirmidhi 3895"},
                    {"text": "تم میں سب سے بہتر وہ ہے جو گھر والوں کے لیے بہتر ہو", "title": "ترمذی", "mode": "dua"},
                    (0.5, 0.45)),
    "prayer_times": ({"items": ["Fajr: 05:12", "Dhuhr: 12:04", "Asr: 15:01"], "value": 2, "title": "Lahore"},
                     {"items": ["فجر: 05:12", "ظہر: 12:04"], "title": "لاہور"}, (0.5, 0.55)),
    "geometric_frame": ({"text": "Ramadan Reminders"}, {"text": "رمضان"}, (0.5, 0.5)),
}


def setUpModule():
    _SAVED.append(fonts.state())


def tearDownModule():
    overlay_renderer.clear_frame_cache()
    motion_presets._MEASURED.clear()
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it (the leak guard counts it).


def ink_centre(frame: np.ndarray) -> tuple[float, float]:
    ys, xs = np.nonzero(frame[:, :, 3] > 40)
    return (xs.min() + xs.max()) / 2 / frame.shape[1], (ys.min() + ys.max()) / 2 / frame.shape[0]


class LibraryCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        motion_overlay.attach(Editor)
        anim_library.attach(Editor)
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-anim-library-"))

    @classmethod
    def tearDownClass(cls):
        overlay_renderer.clear_frame_cache()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        self.editor = Editor(Project.new("Animations"))
        self.editor.set_sequence_settings(width=W, height=H, fps=FPS)
        self.editor.motion_asset_library = motion_assets.fixture_library(
            Path(tempfile.mkdtemp(prefix="case-", dir=self.folder)) / "data")

    def tearDown(self):
        overlay_renderer.clear_frame_cache()

    def place(self, preset: str, start_ms: int = 0, duration_ms: int = DURATION, **options) -> dict:
        placed = self.editor.insert_motion_overlay(preset, start_ms=start_ms, duration_ms=duration_ms, **options)
        return self.editor.project.source(placed["source_id"]).graphic.overlay


class EveryPresetTests(LibraryCase):
    def test_the_cases_cover_every_preset(self):
        self.assertEqual(set(CASES), set(anim_library.PRESETS))
        self.assertTrue(set(anim_library.PRESETS) <= set(motion_overlay.PRESETS))

    def test_each_preset_makes_a_valid_plan_in_english_and_urdu_and_draws_at_its_place(self):
        self.editor.set_islamic_video("on")  # The Islamic presets too.
        for preset, (english, urdu, place) in CASES.items():
            for language, options in (("en", english), ("ur", urdu)):
                with self.subTest(preset=preset, language=language):
                    plan = self.place(preset, **options)
                    overlay_renderer.validate_plan(plan)
                    frame = overlay_renderer.render_frame(plan, 2000)
                    self.assertGreater(int((frame[:, :, 3] > 200).sum()), 200, "Something solid is drawn")
                    if place is not None:
                        x, y = ink_centre(frame)
                        if place[0] == "start":  # Left for English, right for Urdu (it reads right to left).
                            self.assertLess(x, 0.5) if language == "en" else self.assertGreater(x, 0.5)
                        else:
                            self.assertAlmostEqual(x, place[0], delta=0.12)
                        self.assertAlmostEqual(y, place[1], delta=0.14)
                    if language == "ur":
                        written = [options.get("text", "").replace("*", ""), options.get("title", ""),
                                   *options.get("items", ())]
                        texts = " ".join(layer["text"] for layer in plan["layers"] if layer["kind"] == "text")
                        for word in " ".join(written).split():
                            if any("؀" <= letter <= "ۿ" for letter in word):
                                self.assertIn(word.split(":")[0], texts, "Urdu words are kept as written")

    def test_the_serif_lines_never_touch_and_sit_in_the_captions_zone(self):
        def settled(value):
            return value[-1]["v"] if isinstance(value, list) else value

        for text in ("and the *Reason* why I say", "اور *وجہ* یہ ہے"):
            with self.subTest(text=text):
                plan = anim_library.plan("serif_keyword", 1080, 1920, FPS, DURATION, text=text)
                boxes = {}
                for layer in plan["layers"]:
                    if layer["id"] in ("before", "key", "after"):
                        _w, h = motion_presets._measure(layer)  # The ink box the engine draws.
                        top = settled(layer["transform"]["y"]) - layer["anchor"][1]
                        boxes[layer["id"]] = (top, top + h)
                key_height = boxes["key"][1] - boxes["key"][0]
                self.assertGreaterEqual(boxes["key"][0] - boxes["before"][1], 0.04 * key_height, "Gap above")
                self.assertGreaterEqual(boxes["after"][0] - boxes["key"][1], 0.04 * key_height, "Gap below")
                middle = (boxes["key"][0] + boxes["key"][1]) / 2 / 1920
                self.assertTrue(0.62 <= middle <= 0.70, "In the captions zone, below the face")

    def test_pointers_draw_on_their_point(self):
        for preset in ("callout_pointer", "location_pin"):
            with self.subTest(preset=preset):
                frame = overlay_renderer.render_frame(self.place(preset, text="Here", x=0.3, y=0.5), 2000)
                patch = frame[int(0.5 * H) - 12:int(0.5 * H) + 12, int(0.3 * W) - 12:int(0.3 * W) + 12, 3]
                self.assertTrue((patch > 100).any(), "Drawn at x / y")
        frame = overlay_renderer.render_frame(self.place("spotlight", x=0.5, y=0.4, size=0.4), 2000)
        self.assertLess(int(frame[int(0.4 * H), int(0.5 * W), 3]), 10, "The spot itself stays clear")
        self.assertGreater(int(frame[10, 10, 3]), 120, "Everything else goes dark")

    def test_in_within_400_ms_and_gone_at_the_end(self):
        self.editor.set_islamic_video("on")
        for preset, (english, _urdu, _place) in CASES.items():
            with self.subTest(preset=preset):
                plan = overlay_renderer.compile_plan(self.place(preset, **english))
                first = overlay_renderer.render_frame(plan, 0)
                settled = overlay_renderer.render_frame(plan, 450)
                last = overlay_renderer.render_frame(plan, DURATION - 1)
                self.assertLess(int(first[:, :, 3].max()), 140, "It comes in (not all there at once)")
                self.assertGreater(int(settled[:, :, 3].max()), 200, "In by 400 ms")
                self.assertLess(int(last[:, :, 3].max()), 60, "Gone at its end (out in 150-300 ms)")

    def test_never_over_a_protected_part(self):
        from project import Source, new_id
        talk = Source(new_id(), str(self.folder / "talk.mp4"), "talk.mp4", "Video", 4000, True, True, W, H)
        self.editor.project.sources.append(talk)  # A recording in the Media Bin (no file needed for this check).
        self.editor.add_clip(talk.id, "v1", start_ms=0, in_ms=0, duration_ms=4000)
        self.editor.set_source_protected_ranges(talk.id, [[1000, 2000]])
        before = self.editor.project.to_dict()
        for preset, (english, _urdu, _place) in CASES.items():
            with self.subTest(preset=preset), self.assertRaisesRegex(ValueError, "protected part"):
                self.editor.insert_motion_overlay(preset, start_ms=500, duration_ms=1000, **english)
        self.assertEqual(self.editor.project.to_dict(), before)
        self.place("stat_card", start_ms=2000, duration_ms=1500, text="155")  # After it: fine.


class WordsAndValuesTests(LibraryCase):
    def test_wrong_requests_say_why(self):
        for args, words in (
                ({"preset": "serif_keyword"}, "needs its words"),
                ({"preset": "serif_keyword", "text": "a *b* *c*"}, "ONE key word"),
                ({"preset": "quiz_card", "text": "Q?", "items": ["a", "b"]}, "right option"),
                ({"preset": "quiz_card", "text": "Q?", "items": ["a", "b"], "value": 3}, "right option"),
                ({"preset": "quiz_card", "text": "Q?"}, "2-4 options"),
                ({"preset": "rating_stars", "value": 5.5}, "from 0 to 5"),
                ({"preset": "stat_card", "text": "5", "value": 2}, "takes no value"),
                ({"preset": "bar_chart", "items": ["a: 1"]}, "2-6 items"),
                ({"preset": "bar_chart", "items": ["a: 1", "b: many"]}, "has no number"),
                ({"preset": "line_chart", "items": ["a: 1", "b: 2"]}, "3-8 points"),
                ({"preset": "pros_cons", "items": ["Fast", "Free"]}, "starting with \\+"),
                ({"preset": "lower_third", "text": QUOTATION}, "Arabic quotation"),
                ({"preset": "quote_card", "text": "Hi", "items": [QUOTATION]}, "Arabic quotation"),
                ({"preset": "quote_card", "text": "Hi", "mode": "big"}, "mode is one of"),
                ({"preset": "spotlight", "items": ["a"]}, "takes no items"),
                ({"preset": "stat_card", "text": "1", "image": "x.png"}, "takes no image"),
                ({"preset": "lower_third", "text": "Sam", "asset_ids": ["tabler:star"]}, "takes no asset_ids"),
                ({"preset": "lower_third", "text": "Sam", "asset_id": "tabler:star"}, "takes no asset_id"),
                ({"preset": "news_banner", "text": "x" * 80}, "at most 70"),
                ({"preset": "hadith_card", "text": "The best of you"}, "Islamic videos only"),
                ({"preset": "prayer_times", "items": ["Fajr: 05:12", "Asr: 15:01"]}, "Islamic videos only")):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, words):
                self.editor.insert_motion_overlay(start_ms=0, duration_ms=DURATION, **args)
        self.assertFalse(self.editor.project.clips, "Nothing was placed")

    def test_the_islamic_presets_in_an_islamic_video_take_only_the_owners_words(self):
        self.editor.set_islamic_video("on")
        plan = self.place("hadith_card", text="The best of you are best to their families.", title="Tirmidhi 3895")
        texts = [layer["text"] for layer in plan["layers"] if layer["kind"] == "text"]
        self.assertIn("The best of you are best to their families.", texts)
        with self.assertRaisesRegex(ValueError, "Arabic quotation"):
            self.editor.insert_motion_overlay("hadith_card", text=QUOTATION, duration_ms=DURATION)
        with self.assertRaisesRegex(ValueError, "row from 1 to 2"):
            self.editor.insert_motion_overlay("prayer_times", items=["Fajr: 05:12", "Asr: 15:01"], value=3,
                                              duration_ms=DURATION)

    def test_numbers_roll_and_values_read_right(self):
        plan = self.place("stat_card", text="1,250", title="Students")
        shown = [layer["text"] for layer in plan["layers"] if layer["id"].startswith("number")]
        self.assertGreater(len(shown), 5, "The number rolls through several values")
        self.assertEqual(shown[0], "0")
        self.assertEqual(shown[-1], "1,250", "It ends on the number as written")
        self.assertEqual(anim_library._pair("Fajr: 05:12"), ("Fajr", "05:12"))
        self.assertEqual(anim_library._pair("Size: 1,450 sq ft"), ("Size", "1,450 sq ft"))
        self.assertEqual(anim_library._pair("Result = 154%"), ("Result", "154%"))
        plan = self.place("price_tag", start_ms=4000, text="$899", items=["$1,299"])
        self.assertIn("-31%", [layer.get("text") for layer in plan["layers"]], "The discount is worked out")
        plan = self.place("rating_stars", start_ms=8000, value=3.5)
        stars = [layer for layer in plan["layers"] if layer["id"].startswith("star") and "ring" not in layer["id"]]
        self.assertEqual(len(stars), 4, "Three full stars and a half star")

    def test_a_place_and_a_size_move_and_scale(self):
        base, moved, sized = (overlay_renderer.render_frame(motion_overlay.build_plan(
            "stat_card", W, H, FPS, DURATION, text="155", title="Homes", **extra), 2000) for extra in (
            {}, {"x": 0.5, "y": 0.3}, {"size": 0.4}))
        self.assertAlmostEqual(ink_centre(moved)[1], 0.3, delta=0.08)
        self.assertLess(int((sized[:, :, 3] > 0).sum()), int((base[:, :, 3] > 0).sum()))


class CatalogAndCardsTests(LibraryCase):
    def test_the_command_offers_every_preset_and_mode(self):
        spec = command_layer.get("graphic.insert_motion_overlay")
        params = {param.name: param for param in spec.params}
        self.assertTrue(set(anim_library.PRESETS) <= set(params["preset"].choices))
        modes = {mode for preset in anim_library.MODES.values() for mode in preset}
        self.assertTrue(modes <= set(params["mode"].choices))
        result = command_layer.run(self.editor, "graphic.insert_motion_overlay",
                                   {"preset": "compare_bars", "items": ["Result: 154%", "Effort: 100%"],
                                    "duration_ms": 2500})
        self.assertEqual(result["preset"], "compare_bars")

    def test_every_preset_has_a_full_knowledge_card(self):
        cards = anim_library.preset_cards()
        self.assertEqual(set(cards), set(anim_library.PRESETS))
        commands = brain_knowledge.registered_commands()
        for preset, card in cards.items():
            with self.subTest(preset=preset):
                for field in ("when", "not_when", "why", "where", "how", "by_kind", "pairs_with", "limits"):
                    self.assertTrue(card.get(field), f"{preset} has {field}")
                self.assertIn("recitation", card["not_when"])
                self.assertTrue(set(card["by_kind"]) <= set(edit_brief.KINDS))
                self.assertTrue(set(card["pairs_with"]) <= set(commands))
                self.assertFalse(set(card) - set(brain_knowledge.CARD_FIELDS) - {"how"})
        data = json.loads(anim_library.CARDS_FILE.read_text(encoding="utf-8"))
        self.assertIn("motion.anim_presets", data["commands"])
        self.assertFalse([line for line in brain_knowledge.problems() if "animation_library" in line])

    def test_anim_presets_finds_the_right_preset(self):
        found = self.editor.anim_presets(words="price discount", limit=3)
        self.assertEqual(found["presets"][0]["preset"], "price_tag")
        self.assertIn("how", found["presets"][0])
        every = self.editor.anim_presets(limit=30)["presets"]
        self.assertFalse({item["preset"] for item in every} & set(anim_library.ISLAMIC_ONLY),
                         "The Islamic presets only in an Islamic video")
        self.editor.set_islamic_video("on")
        found = self.editor.anim_presets(words="prayer times", kind="bayan_short")
        self.assertEqual(found["presets"][0]["preset"], "prayer_times")
        self.assertEqual(list(found["presets"][0]["by_kind"]), ["bayan_short"])
        self.assertIn("recitation", self.editor.anim_presets(kind="recitation")["note"])


if __name__ == "__main__":
    unittest.main()
