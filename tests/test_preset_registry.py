"""The preset registry (preset_registry.py; fix prompt Phase 4.1): every ready preset of the code has one record and
every record names a preset of the code; the records' facts come from the code (words, modes, item limits, values,
needs, palette roles), not from copies; choose() picks by what the moment SAYS (a number gets a number preset, a
list a list preset, a question a bubble ...) in English, Roman Urdu and Urdu, never on a verse, a hadith or a dua,
keeps to the aspect, the energy and the Islamic rules, does not repeat a preset while others fit, and gives the
same answer every time; fill() gives arguments the presets accept."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import anim_library
import command_catalog
import edit_compile
import fonts
import footage_layouts
import motion_look
import motion_overlay
import motion_presets
import overlay_renderer
import preset_registry as registry
import reference_match

W, H, FPS = 540, 960, 30
QUOTATION = "إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ"
_SAVED = []


def setUpModule():
    _SAVED.append(fonts.state())


def tearDownModule():
    overlay_renderer.clear_frame_cache()
    motion_presets._MEASURED.clear()
    registry.records.cache_clear()
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it (the leak guard counts it).


def fresh(case: unittest.TestCase) -> None:
    """Records built again from the code now, and again after the test (its patches undone)."""
    registry.records.cache_clear()
    case.addCleanup(registry.records.cache_clear)


def ids(found) -> list[str]:
    return [item.id for item in found]


class CoverageTest(unittest.TestCase):
    def test_every_preset_of_the_code_has_one_record(self):
        code = {"overlay": set(motion_overlay.PRESETS), "moment": set(reference_match.MOMENTS),
                "layout": set(footage_layouts.METHODS), "speaker": set(motion_presets.LAYOUTS)}
        self.assertEqual(registry.missing(), [])
        for source, names in code.items():
            have = {item.name for item in registry.records() if item.source == source}
            self.assertEqual(have, names, source)
        every = ids(registry.records())
        self.assertEqual(len(every), len(set(every)))
        self.assertEqual(registry.counts()["all"], sum(len(names) for names in code.values()))
        self.assertGreaterEqual(registry.counts()["overlay"], 45)

    def test_a_new_preset_without_a_record_is_named(self):
        with mock.patch.dict(motion_overlay.PRESETS, {"new_glow": "A new glow."}):
            self.assertEqual(registry.missing(),
                             ["overlay.new_glow has no record (add its row to preset_registry.TRAITS)."])
        with mock.patch.dict(reference_match.MOMENTS, {"new_moment": {"about": "x", "build": None, "params": {}}}):
            self.assertIn("moment.new_moment has no record (add its row to preset_registry.TRAITS).",
                          registry.missing())

    def test_a_record_for_a_preset_that_does_not_exist_is_named(self):
        with mock.patch.dict(registry.TRAITS["overlay"], {"ghost_card": registry._t(("number",), "calm", ("top",))}):
            self.assertEqual(registry.missing(), ["overlay.ghost_card is in TRAITS but the code has no such preset."])

    def test_every_record_is_placeable_by_a_catalog_command(self):
        entries = {entry["id"]: entry for entry in command_catalog.ENTRIES}
        for item in registry.records():
            with self.subTest(item.id):
                self.assertIn(item.command, entries)
                ranges = entries[item.command]["ranges"]
                for key, value in item.args.items():
                    self.assertIn(value, ranges[key]["choices"])
                for kind, mode in item.mode_for.items():
                    self.assertIn(kind, item.fits)
                    self.assertIn(mode, item.modes)
                    self.assertIn(mode, ranges["mode"]["choices"])

    def test_every_record_is_complete_and_uses_known_words(self):
        for item in registry.records():
            with self.subTest(item.id):
                self.assertTrue(item.shows.strip())
                self.assertTrue(item.avoid.strip())
                self.assertIn(item.family, edit_compile.FAMILIES)
                self.assertIn(item.energy, registry.ENERGIES)
                self.assertIn(item.islamic, registry.ISLAMIC)
                self.assertTrue(set(item.fits) <= set(registry.KINDS), item.fits)
                self.assertTrue(set(item.requires) <= set(registry.KINDS), item.requires)
                self.assertTrue(set(item.places) and set(item.places) <= set(registry.PLACES))
                self.assertTrue(set(item.aspects) and set(item.aspects) <= set(registry.ASPECTS))
                self.assertTrue(set(item.needs) <= set(registry.NEEDS))
                self.assertTrue(set(item.palette_roles) <= set(motion_look.PALETTE_ROLES))
                if item.standalone:
                    self.assertTrue(item.fits, "a preset the brain can choose fits some moment")
                json.dumps(item.summary(), ensure_ascii=False)
        self.assertEqual({item.name for item in registry.records() if item.islamic == "only"},
                         set(anim_library.ISLAMIC_ONLY))


class FactsFromTheCodeTest(unittest.TestCase):
    def test_words_modes_and_limits_are_the_codes(self):
        stat = registry.record("overlay.stat_card")
        self.assertEqual(stat.shows, anim_library.PRESETS["stat_card"])
        self.assertEqual(stat.modes, anim_library.MODES["stat_card"])
        self.assertEqual(registry.record("overlay.bar_chart").items, anim_library.ITEM_LIMITS["bar_chart"])
        self.assertEqual(registry.record("overlay.word_wall").items, (0, motion_presets.UI_ITEM_LIMITS["word_wall"]))
        self.assertEqual(registry.record("overlay.progress_line").value, motion_presets.UI_VALUES["progress_line"])
        self.assertEqual(registry.record("moment.value_ring").shows, reference_match.MOMENTS["value_ring"]["about"])
        self.assertEqual(registry.record("speaker.speaker_side").shows, motion_presets.LAYOUTS["speaker_side"])
        self.assertIn("asset", registry.record("overlay.icon_glow").needs)
        self.assertIn("image", registry.record("overlay.photo_card").needs)
        self.assertIn("assets", registry.record("overlay.icon_row").needs)
        self.assertIn("mask", registry.record("layout.cutout_sticker").needs)
        self.assertEqual(registry.record("layout.split_layout").command, "layout.split")

    def test_a_change_in_the_code_shows_in_the_record(self):
        fresh(self)
        with mock.patch.dict(anim_library.ITEM_LIMITS, {"bar_chart": (3, 5)}), \
                mock.patch.dict(motion_overlay.PRESETS, {"bar_chart": "Bars, said again."}):
            registry.records.cache_clear()
            chart = registry.record("overlay.bar_chart")
        self.assertEqual(chart.items, (3, 5))
        self.assertEqual(chart.shows, "Bars, said again.")

    def test_palette_roles_are_read_from_the_drawing_code(self):
        self.assertEqual(registry.record("overlay.text_pop").palette_roles, ("ring", "text"))
        self.assertEqual(registry.record("overlay.light_sweep").palette_roles, ("cream", "ring"))
        self.assertIn("accent", registry.record("overlay.pill_label").palette_roles)
        self.assertIn("navy", registry.record("overlay.stat_card").palette_roles)  # Through its glass card.
        self.assertIn("stage", registry.record("overlay.grid_stage").palette_roles)

    def test_the_knowledge_cards_say_when_and_when_not(self):
        cards = anim_library.preset_cards()
        self.assertEqual(registry.record("overlay.quote_card").when, cards["quote_card"]["when"])
        self.assertIn(cards["quote_card"]["not_when"], registry.record("overlay.quote_card").avoid)


class MeaningTest(unittest.TestCase):
    def first(self, text: str, **options):
        found = registry.choose(text, **options)
        self.assertTrue(found, text)
        return found[0]

    def test_kinds_are_read_in_three_languages(self):
        cases = {"number": ("We fed 500 families", "paanch saal pehle", "پانچ سال پہلے"),
                 "list": ("Patience, prayer and charity", "sabr, shukr aur dua", "صبر، شکر اور دعا"),
                 "question": ("Why do we lose hope?", "kya aap jaante hain", "کیا آپ جانتے ہیں"),
                 "contrast": ("But the real problem is fear", "lekin asal baat yeh hai", "لیکن اصل بات"),
                 "name": ("My name is Ahmed Khan", "Maulana Tariq ka bayan", "مولانا طارق"),
                 "comparison": ("Cash vs card", "pehle aur baad ka farq", "دونوں کا مقابلہ"),
                 "wrong_idea": ("That is a myth", "yeh ghalat hai", "یہ غلط ہے"),
                 "percent": ("70% of people quit", "sattar fisad log", "ستر فیصد"),
                 "chapter": ("Next, the second lesson", "doosri baat", "دوسری بات")}
        for kind, texts in cases.items():
            for text in texts:
                with self.subTest(kind=kind, text=text):
                    self.assertIn(kind, registry.kinds(text))
        self.assertNotIn("number", registry.kinds("Do this with your heart"))
        self.assertNotIn("question", registry.kinds("He prays at night"))
        self.assertNotIn("list", registry.kinds("I take a great deal of care, and I love it"))

    def test_a_number_moment_gets_a_number_preset(self):
        for text in ("We fed 500 families this year", "paanch hazaar log aaye", "Ramadan mein 1,200 khaane"):
            with self.subTest(text):
                best = self.first(text)
                self.assertEqual(best.matched, "number")
                self.assertIn(best.name, ("stat_card", "number_ring", "count_grid", "value_ring"))

    def test_the_telling_kind_of_number_wins(self):
        self.assertIn(self.first("70% of people give up").name, ("progress_line", "number_ring", "compare_bars"))
        self.assertEqual(self.first("The course price is $49").name, "price_tag")
        self.assertEqual(self.first("A 30 days challenge").name, "day_grid")
        self.assertEqual(self.first("Fajr 05:12, Maghrib 18:40", islamic=True).name, "prayer_times")

    def test_a_list_moment_gets_a_list_preset(self):
        for text in ("Patience, prayer and charity", "sabr, shukr aur dua", "صبر، شکر اور دعا"):
            with self.subTest(text):
                found = registry.choose(text, count=3)
                self.assertTrue(found)
                for item in found:
                    self.assertEqual(item.matched, "list")
                    self.assertIn("list", item.fits)
        checklist = registry.choose("Patience, prayer and charity", have=("text",), families=("cards",))
        self.assertEqual(checklist[0].name, "info_card")
        self.assertEqual(checklist[0].place_args(), {"preset": "info_card", "mode": "checklist"})

    def test_a_question_gets_a_bubble_a_contrast_its_word_a_name_a_label(self):
        bubble = self.first("Why do we lose hope?")
        self.assertEqual((bubble.name, bubble.place_args()["mode"]), ("message_bubble", "question"))
        self.assertEqual(self.first("kya aap jaante hain?").name, "message_bubble")
        self.assertEqual(self.first("Lekin asal baat yeh hai").name, "inverted_word")
        self.assertEqual(self.first("But the real problem is fear").name, "inverted_word")
        self.assertIn(self.first("My name is Ahmed Khan", islamic=True).name, ("lower_third", "podcast_speaker"))
        self.assertEqual(self.first('He said "Never give up"').name, "quote_card")
        ending = self.first("Subscribe and share this video")
        self.assertIn(ending.name, ("follow_card", "message_bubble"))
        self.assertEqual(self.first("Next, the second lesson", kind="chapter").matched, "chapter")

    def test_nothing_on_a_verse_a_hadith_or_a_dua(self):
        for text in (QUOTATION, f"The Prophet said {QUOTATION}", "Allah says in the Quran: be patient",
                     "Rasool Allah ﷺ ne farmaya", "حدیث میں ارشاد ہے", "The hadith says: smile"):
            with self.subTest(text):
                self.assertTrue(registry.sacred(text))
                self.assertEqual(registry.choose(text), [])
                self.assertEqual(registry.choose(text, kind="quote"), [])
        self.assertEqual(registry.choose("Patience, prayer and charity", kind="recitation"), [])
        self.assertFalse(registry.sacred("Allah loves the patient"))  # Naming Allah is not a quotation.
        self.assertTrue(registry.choose("Allah loves the patient"))

    def test_a_card_for_the_owners_own_translation_only_in_an_islamic_video(self):
        text = "The best of you are best to their families"
        self.assertEqual(registry.choose(text, kind="owner_quote"), [])
        self.assertEqual(self.first(text, kind="owner_quote", islamic=True).name, "hadith_card")


class RulesTest(unittest.TestCase):
    def test_no_repeat_while_others_fit(self):
        text = "We fed 500 families this year"
        first = registry.choose(text, count=1)[0]
        again = registry.choose(text, used=[first.id], count=3)
        self.assertNotIn(first.id, ids(again))
        by_name = registry.choose(text, used=[first.name], count=3)
        self.assertNotIn(first.id, ids(by_name))
        every = registry.choose(text, count=50)
        last = registry.choose(text, used=ids(every), count=50)  # All used: the least recently used first.
        self.assertEqual(set(ids(last)), set(ids(every)))
        self.assertEqual(last[0].id, every[0].id)
        seen = []
        for _turn in range(4):
            seen.append(registry.choose(text, used=seen, count=1)[0].id)
        self.assertEqual(len(set(seen)), 4)

    def test_the_aspect_is_kept(self):
        tall_only = {item.id for item in registry.records() if item.aspects == ("vertical",)}
        self.assertTrue(tall_only)
        for text in ("Check my website profile page", "Patience, prayer and charity", "Many tools and ideas"):
            wide = ids(registry.choose(text, aspect="landscape", count=50))
            self.assertFalse(set(wide) & tall_only, text)
        tall = ids(registry.choose("Check my website profile page", aspect="vertical", count=50))
        self.assertIn("moment.phone_stage", tall)

    def test_the_energy_is_kept(self):
        for text in ("We fed 500 families", "But the real problem is fear", "Why do we lose hope?"):
            calm = registry.choose(text, energy="calm", count=50)
            self.assertFalse([item.id for item in calm if item.energy == "high"], text)
        high = ids(registry.choose("We fed 500 families", energy="high", count=50))
        self.assertIn("overlay.number_ring", high)
        self.assertEqual(registry.energy_for(1), "calm")
        self.assertEqual(registry.energy_for(6), "medium")
        self.assertEqual(registry.energy_for(40), "high")

    def test_islamic_rules(self):
        playful = {item.id for item in registry.records() if item.playful or item.islamic == "no"}
        only = {item.id for item in registry.records() if item.islamic == "only"}
        for text in ("My name is Ahmed Khan", "Sabr ek noor hai", "The course price is $49", "Breaking news today"):
            with self.subTest(text):
                islamic = set(ids(registry.choose(text, islamic=True, count=50)))
                general = set(ids(registry.choose(text, islamic=False, count=50)))
                self.assertFalse(islamic & playful)
                self.assertFalse(general & only)
        self.assertIn("overlay.name_tag_sticker", ids(registry.choose("My name is Ahmed Khan", count=50)))
        self.assertIn("overlay.geometric_frame", ids(registry.choose("Sabr ek noor hai", islamic=True, count=50)))

    def test_what_the_caller_has(self):
        text = "This old phone"
        self.assertNotIn("overlay.photo_card", ids(registry.choose(text, kind="thing", count=50)))
        found = ids(registry.choose(text, kind="thing", have=("text", "image"), count=50))
        self.assertIn("overlay.photo_card", found)
        self.assertNotIn("overlay.icon_glow", found)
        self.assertIn("overlay.icon_glow", ids(registry.choose(text, kind="thing", have=("asset",), count=50)))
        no_layouts = registry.choose("Patience, prayer and charity", have=("text",), count=50)
        self.assertFalse([item for item in no_layouts if "clip" in item.needs])
        cards = registry.choose("Patience, prayer and charity", families=("cards",), count=50)
        self.assertTrue(cards and all(item.family == "cards" for item in cards))

    def test_companions_are_never_chosen_alone(self):
        companions = {item.id for item in registry.records() if not item.standalone}
        self.assertIn("overlay.drawn_underline", companions)
        for text in ("That is a myth", "Sabr", "Patience, prayer and charity", "Why?"):
            self.assertFalse(set(ids(registry.choose(text, count=50))) & companions, text)

    def test_the_same_answer_every_time(self):
        texts = ("We fed 500 families", "sabr, shukr aur dua", "کیا آپ جانتے ہیں؟", "Next, the second lesson")
        first = [[item.summary() for item in registry.choose(text, count=5)] for text in texts]
        registry.records.cache_clear()
        again = [[item.summary() for item in registry.choose(text, count=5)] for text in texts]
        self.assertEqual(first, again)

    def test_bad_arguments_are_refused(self):
        with self.assertRaises(ValueError):
            registry.choose("x", energy="wild")
        with self.assertRaises(ValueError):
            registry.choose("x", aspect="square")
        with self.assertRaises(ValueError):
            registry.choose("x", kind="nonsense")


class FillTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def build(self, filled: dict) -> None:
        args = dict(filled["args"])
        if filled["cmd"] == "graphic.insert_ui_moment":
            plan = reference_match.moment_plan(args["moment"], W, H, FPS, 2500, args["params"])
            self.assertTrue(plan["layers"])
            return
        preset = args.pop("preset")
        motion_overlay._batch_options(preset, args.get("text", ""), args.get("items"), args.get("title", ""), "", 0,
                                      args.get("mode", ""))  # The command's own checks of the words.
        if preset == "falling_assets":  # Its asset video is fetched by the command itself (motion_overlay._ui_values).
            self.assertIn(args.get("mode", "paper"), motion_presets.FALLING_ASSETS)
            return
        plan = motion_overlay.build_plan(preset, W, H, FPS, 2500, **args)
        self.assertTrue(plan["layers"])

    def test_chosen_presets_are_filled_from_the_moments_words(self):
        texts = ("We fed 500 families this year", "70% of people give up", "The course price is $49",
                 "Patience, prayer and charity", "sabr, shukr aur dua", "Why do we lose hope?",
                 "But the real problem is fear", "My name is Ahmed Khan", 'He said "Never give up"',
                 "Subscribe and share this video", "A 30 days challenge", "Sabr ek noor hai")
        built = 0
        for text in texts:
            for item in registry.choose(text, have=("text",), count=4):
                with self.subTest(text=text, preset=item.id):
                    filled = registry.fill(item, text)
                    if filled is None:
                        continue
                    self.assertEqual(filled["cmd"], item.command)
                    self.build(filled)
                    built += 1
        self.assertGreaterEqual(built, 25)

    def test_fill_takes_the_moments_own_words(self):
        stat = registry.choose("We fed 500 families this year", count=1)[0]
        self.assertEqual(registry.fill(stat, "We fed 500 families this year")["args"]["text"], "500")
        ring = registry.fill(registry.record("moment.value_ring"), "70% of people give up")["args"]["params"]
        self.assertEqual((ring["to"], ring["suffix"]), (70.0, "%"))
        pills = registry.choose("sabr, shukr aur dua", count=1)[0]
        self.assertEqual(registry.fill(pills, "sabr, shukr aur dua")["args"]["items"], ["sabr", "shukr", "dua"])
        word = registry.fill(registry.record("moment.inverted_word"), "Lekin asal baat yeh hai")
        self.assertEqual(word["args"]["params"]["text"], "LEKIN")
        label = registry.record("overlay.lower_third")
        self.assertEqual(registry.fill(label, "My name is Ahmed Khan")["args"]["text"], "Ahmed Khan")
        self.assertEqual(registry.fill(label, "Maulana Tariq ka bayan")["args"]["text"], "Maulana Tariq")
        self.assertIsNone(registry.fill(registry.record("overlay.bar_chart"), "Patience and prayer"))
        self.assertIsNone(registry.fill(stat, QUOTATION))

    def test_clients_are_people_and_their_rows_show_the_people_he_names(self):
        # The owner's approved IMG_7188 edit like b1v03 (16 Nov 2026): the notice stack on "This is where
        # businesses and clients trust", the client rows on "start working with clients" - no list is said there.
        # Since the proof of 20 Nov 2026 the rows show the people words he says, never the piece's sample names
        # ("Ali, Sara, Usman": the owner's rule, never a name that is not said).
        for line in ("This is where businesses and clients trust", "How does an editor start working with clients",
                     "Customers kept coming back", "mere clients ne"):
            self.assertIn("people", registry.kinds(line), line)
        rows = {"moment.notice_stack": [{"name": "Businesses", "text": ""}, {"name": "Clients", "text": ""}],
                "moment.link_rows": [{"title": "Businesses", "note": ""}, {"title": "Clients", "note": ""}]}
        for piece in ("moment.notice_stack", "moment.link_rows"):
            filled = registry.fill(registry.record(piece), "This is where businesses and clients trust")
            self.assertEqual(filled["args"]["params"], {"rows": rows[piece]}, "the people he says, no sample")
            self.assertIsNone(registry.fill(registry.record(piece), "The real secret is a personal brand"),
                              "no people, no list: nothing")


if __name__ == "__main__":
    unittest.main()
