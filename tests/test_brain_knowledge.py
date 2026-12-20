"""The edit brain's knowledge (brain_knowledge.py, knowledge/; owner's requests 102-103): one card per registered
command (a command without a card, or a card for a command that does not exist, fails here - so every update
keeps the knowledge complete), the glossary and platforms, reading the owner's instruction in English, Roman Urdu
and Urdu, the short cards a 4B planner gets, the model routing table and Help > What Cutroom Can Do."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import brain_knowledge as bk
import command_catalog
import command_layer

command_catalog.install_commands()


class FakeProvider:
    """A model that answers the closed question with a fixed answer and records what it was asked."""

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    def complete_json(self, system, prompt, schema, **_options):
        self.asked.append((system, prompt, schema))
        return self.answer


class NeverAsked:
    def complete_json(self, *_args, **_options):
        raise AssertionError("The model must not be asked when the rules read every word.")


class CompletenessTests(unittest.TestCase):
    def test_every_registered_command_has_one_card_and_every_card_names_a_command(self):
        self.assertEqual(bk.problems(), [])

    def test_a_new_command_without_a_card_and_a_card_without_a_command_are_named(self):
        registry = bk.registered_commands()
        registry["test.brand_new"] = {"id": "test.brand_new", "title": "Brand new", "description": "New.",
                                      "use_when": "Never.", "params": [], "goals": []}
        del registry["clip.split"]
        found = bk.problems(registry)
        self.assertTrue(any(line.startswith("No card for the command test.brand_new") for line in found), found)
        self.assertTrue(any("clip.split: no such command" in line for line in found), found)

    def test_every_command_is_in_the_registry_or_a_first_party_extension(self):
        every = bk.registered_commands()
        self.assertTrue(set(command_layer.REGISTRY) <= set(every))
        extension = bk.extension_commands()
        for command_id in ("asset.search", "asset.fetch", "asset.credits", "publish.prepare", "publish.upload"):
            with self.subTest(command=command_id):
                self.assertIn(command_id, extension)
                self.assertGreater(len(extension[command_id]["use_when"]), 10)
                self.assertTrue(extension[command_id]["source"].startswith("extension "))

    def test_cards_carry_the_catalog_facts_and_the_editor_notes(self):
        every = bk.cards()
        self.assertEqual(len(every), len(bk.registered_commands()))
        spec = command_layer.get("timeline.extract_many")
        card = every["timeline.extract_many"]
        self.assertEqual((card.what, card.use_when, card.family), (spec.description, spec.use_when, "cutting"))
        self.assertEqual([param["name"] for param in card.params], [param.name for param in spec.params])
        self.assertIn("protected range", card.notes["limits"])
        self.assertIn("bayan_long", card.notes["by_kind"])
        numbers = bk.counts()
        self.assertGreaterEqual(numbers["with_notes"], 80)
        self.assertEqual(numbers["cards"], len(every))
        # 17 Nov 2026 (the owner: Vidu uses the tools like a pro): every tool a model may use has an editor's
        # notes - when, when not, where - not only the catalog's one line.
        bare = sorted(card.id for card in every.values() if not card.owner_only and not card.has_notes())
        self.assertEqual(bare, [], "tools without an editor's notes")

    def test_a_long_use_when_is_shortened_never_left_out(self):
        card = bk.Card("demo.tool", "Demo", "Does a demo thing to the picture.", "", family="cutting",
                       notes={"when": "A moment needs it " + "and it really needs it " * 40 + "."})
        text = card.short(max_chars=300)
        self.assertLessEqual(len(text), 300 + 4)
        self.assertIn("Use when: A moment needs it", text)

    def test_protection_and_a_kind_s_main_tools_are_never_pushed_out_by_longer_cards(self):
        for intents, kind in (([], "bayan_long"), ([], "recitation"), (["short_video", "hook"], "bayan_short")):
            picked = [entry["id"] for entry in bk.relevant_cards(intents, kind)]
            self.assertIn("media.protect_ranges", picked, kind)
            gloss = {concept["id"]: concept for concept in bk.glossary()["concepts"]}
            every = bk.cards()
            for first in (intents or list(bk.KIND_INTENTS[kind]))[:2]:
                main = next(tool for tool in gloss[first]["tools"] if tool in every and not every[tool].owner_only)
                self.assertIn(main, picked, (kind, first))

    def test_owner_only_commands_are_marked_and_never_offered_to_a_model(self):
        from auto_plan import NOT_FOR_MODELS
        every = bk.cards()
        for command_id in NOT_FOR_MODELS & set(every):
            self.assertTrue(every[command_id].owner_only, command_id)
        for intents, kind in ((["short_video"], "bayan_short"), (["lower_third", "end_screen"], "bayan_long"),
                              (["publish", "export"], ""), (["remove_object", "background_blur"], "")):
            for entry in bk.relevant_cards(intents, kind, budget_chars=5000, max_cards=30):
                self.assertFalse(every[entry["id"]].owner_only, entry["id"])
                self.assertNotIn(entry["id"], NOT_FOR_MODELS)

    def test_islamic_limits_are_written_on_the_cards_that_touch_recitation(self):
        every = bk.cards()
        for command_id in ("clip.transform", "quran.captions", "audio.background_nasheed", "captions.translate",
                           "broll.apply", "kinetic.insert"):
            with self.subTest(command=command_id):
                text = " ".join(str(value) for value in every[command_id].notes.values()).casefold()
                self.assertTrue("recitation" in text or "verse" in text or "quran" in text, text)


class GlossaryTests(unittest.TestCase):
    def test_the_owners_words_are_all_explained(self):
        ids = {concept["id"] for concept in bk.glossary()["concepts"]}
        wanted = {"short_video", "reel", "tiktok_video", "whatsapp_status", "long_video", "bayan", "reminder",
                  "motion_graphics", "hook", "lower_third", "broll", "card_scene", "kinetic_text",
                  "text_behind_subject", "light_leak", "jl_cut", "punch_in", "safe_area", "cta", "end_screen",
                  "chapters", "vertical_video", "square_video", "landscape_video"}
        self.assertEqual(wanted - ids, set())
        self.assertGreaterEqual(len(ids), 50)

    def test_platforms_have_dated_limits_with_sources(self):
        known = bk.platforms()
        self.assertEqual(set(known), {"youtube_shorts", "instagram_reels", "tiktok", "whatsapp_status",
                                      "youtube_long"})
        self.assertEqual(known["youtube_shorts"]["max_s"], 180)
        self.assertEqual(known["youtube_shorts"]["aspect"], "9:16")
        self.assertEqual(known["youtube_long"]["aspect"], "16:9")
        self.assertTrue(all(source["kind"] == "official" for source in known["youtube_long"]["sources"]))
        for platform in known.values():
            self.assertRegex(platform["sources"][0]["read"], r"^2026-\d\d-\d\d$")


class UnderstandTests(unittest.TestCase):
    def read(self, text, **options):
        return bk.understand(text, provider=options.pop("provider", NeverAsked()), **options)

    def test_isko_reel_bana_do(self):
        seen = self.read("isko reel bana do")
        self.assertEqual((seen["intents"], seen["platform"], seen["aspect"], seen["goal"], seen["language"]),
                         (["reel"], "instagram_reels", "9:16", "daily_short", "roman_ur"))
        self.assertEqual(seen["unread"], [])
        self.assertIn("clip.reframe", seen["cards"])

    def test_motion_graphics_ke_sath(self):
        seen = self.read("motion graphics ke sath")
        self.assertEqual((seen["intents"], seen["goal"]), (["motion_graphics"], "polish"))
        self.assertIn("kinetic.insert", seen["cards"])

    def test_simple_captions(self):
        seen = self.read("simple captions")
        self.assertEqual((seen["intents"], seen["style_words"], seen["language"]), (["captions"], ["simple"], "en"))
        self.assertEqual(seen["style"]["graphics"], "none")
        self.assertEqual(seen["goal"], "captions")

    def test_bayan_ka_short(self):
        seen = self.read("bayan ka short")
        self.assertEqual((seen["kind"], seen["platform"], seen["target_s"]), ("bayan_short", "youtube_shorts", [30, 60]))
        self.assertIn("media.protect_ranges", seen["cards"])

    def test_urdu_script_with_a_length(self):
        seen = self.read("بیان کا شارٹ بنا دو، ۴۵ سیکنڈ")
        self.assertEqual((seen["language"], seen["kind"], seen["length_s"]), ("ur", "bayan_short", 45.0))

    def test_youtube_shorts_is_short_form_and_no_music_is_avoided(self):
        seen = self.read("make a 1-2 minute youtube short with heavy motion graphics, no music")
        self.assertEqual(seen["platform"], "youtube_shorts")
        self.assertEqual(seen["target_s"], [60.0, 120.0])
        self.assertEqual(seen["avoid"], ["music"])
        self.assertEqual(seen["style"]["graphics"], "heavy")
        self.assertNotIn("music", seen["intents"])

    def test_roman_urdu_negation_after_the_word(self):
        seen = self.read("music nahi, sirf nasheed lagao aur pauses hata do")
        self.assertEqual(seen["avoid"], ["music"])
        self.assertEqual(seen["intents"], ["nasheed", "clean_talk"])
        self.assertEqual(seen["goal"], "clean_talk")
        self.assertEqual(seen["unread"], [])

    def test_an_avoided_tool_is_not_offered(self):
        seen = self.read("zoom mat karo, bas captions")
        self.assertEqual((seen["avoid"], seen["intents"]), (["punch_in"], ["captions"]))
        self.assertNotIn("clip.transform", seen["cards"])

    def test_light_of_light_leaks_is_not_a_style(self):
        seen = self.read("family video ko warm look do, light leaks ke sath")
        self.assertEqual(seen["kind"], "family_moment")
        self.assertIn("light_leak", seen["intents"])
        self.assertEqual(seen["style"], {"mood": "warm"})

    def test_a_full_bayan_for_youtube_is_long(self):
        seen = self.read("poora bayan youtube ke liye, lambi video, chapters ke sath")
        self.assertEqual((seen["kind"], seen["platform"], seen["aspect"]), ("bayan_long", "youtube_long", "16:9"))
        self.assertIn("chapters.make", seen["cards"])

    def test_the_video_map_gives_the_kind_and_the_recitation(self):
        talk = {"media": {"duration_ms": 40 * 60_000, "width": 1920, "height": 1080},
                "segments": [{"id": "S001"}], "protected": [{"start_ms": 60_000, "end_ms": 90_000}]}
        seen = self.read("bayan ki video", video_map=talk)
        self.assertEqual(seen["kind"], "bayan_long")
        self.assertTrue(any("recitation" in note for note in seen["notes"]))
        breakfast = {"media": {"duration_ms": 21_000, "width": 1080, "height": 1920}, "segments": [],
                     "protected": []}
        seen = self.read("isko acha sa bana do", video_map=breakfast)
        self.assertEqual((seen["kind"], seen["aspect"]), ("family_moment", "9:16"))

    def test_the_model_is_asked_only_about_unread_words_with_closed_choices(self):
        provider = FakeProvider({"why": "dilchasp means interesting: a strong hook", "intents": ["hook", "nope"],
                                 "avoid": [], "platform": "tiktok", "kind": "", "length_s": 0})
        seen = bk.understand("isko dilchasp banao", provider=provider)
        self.assertEqual(len(provider.asked), 1)
        _system, prompt, schema = provider.asked[0]
        self.assertIn('"dilchasp"', prompt)
        self.assertIn("hook", schema["properties"]["intents"]["items"]["enum"])
        self.assertEqual(schema["required"][0], "why")
        self.assertEqual(seen["intents"], ["hook"])
        self.assertEqual(seen["platform"], "tiktok")
        self.assertIn("intents:hook", seen["by_model"])

    def test_a_failing_model_leaves_the_rules_reading(self):
        class Broken:
            def complete_json(self, *_args, **_options):
                raise RuntimeError("offline")
        seen = bk.understand("reel bana do, thoda dilchasp", provider=Broken())
        self.assertEqual(seen["intents"], ["reel"])
        self.assertTrue(any("rules' reading" in note for note in seen["notes"]))


class RetrievalTests(unittest.TestCase):
    def test_few_short_cards_inside_the_budget(self):
        picked = bk.relevant_cards(["short_video", "captions"], "bayan_short", budget_chars=1800)
        self.assertTrue(2 <= len(picked) <= 10)
        self.assertLessEqual(sum(len(entry["text"]) + 1 for entry in picked), 1800)
        ids = [entry["id"] for entry in picked]
        self.assertIn("media.protect_ranges", ids)
        self.assertTrue(set(ids) <= set(command_layer.REGISTRY))
        self.assertEqual(len(ids), len(set(ids)))

    def test_a_tiny_budget_still_gives_one_card(self):
        picked = bk.relevant_cards(["captions"], "", budget_chars=300)
        self.assertEqual(len(picked), 1)
        self.assertLessEqual(len(picked[0]["text"]), 300)

    def test_a_card_never_loses_its_limits(self):
        card = bk.cards()["timeline.extract_many"]
        text = card.short("bayan_long", max_chars=340)
        self.assertLessEqual(len(text), 340)
        self.assertIn(card.notes["limits"], text)
        self.assertIn(card.notes["by_kind"]["bayan_long"], text)
        self.assertIn(card.notes["limits"], card.short("bayan_long", max_chars=100))

    def test_a_kind_alone_brings_its_usual_tools(self):
        ids = [entry["id"] for entry in bk.relevant_cards([], "bayan_long", budget_chars=4000)]
        self.assertIn("timeline.extract_many", ids)
        self.assertIn("chapters.make", ids)

    def test_the_prompt_blocks(self):
        block = bk.cards_prompt(["lower_third"], "bayan_long", budget_chars=900)
        self.assertTrue(block.startswith("Tools that fit this edit"))
        self.assertIn("template.insert", block)
        self.assertLessEqual(len(block), 900 + 60)
        words = bk.concepts_prompt(["reel", "motion_graphics"])
        self.assertIn("Reel", words)
        self.assertIn("Good practice", words)


class ModelRoutingTests(unittest.TestCase):
    def test_every_routed_task_has_a_row_with_its_real_sides(self):
        import agent_runtime
        from ai_budget import routed_side
        from ai_providers import AISettings, RANK_TASK, ROLE_TASK
        rows = {row["task"]: row for row in bk.model_routing() if row.get("task")}
        members = ("director", *agent_runtime.PLANNERS)  # The members that ask a model.
        tasks = {*AISettings.TASKS, RANK_TASK, *(f"{ROLE_TASK}{name}" for name in members)}
        self.assertEqual(tasks - set(rows), set())
        for name, role in agent_runtime.ROLES.items():  # Every member is explained, the model-free ones too.
            self.assertTrue(any(role.title in row["job"] for row in bk.model_routing()), name)
        for task, row in rows.items():
            for mode in ("local", "paid", "mixed"):
                self.assertEqual(row["sides"][mode], routed_side(task, mode), (task, mode))
        self.assertEqual(rows["role:captions"]["sides"]["mixed"], "local")

    def test_the_named_local_models_are_the_real_defaults(self):
        from ai_providers import PROVIDERS
        rows = {row.get("task") or row["job"]: row for row in bk.model_routing()}
        self.assertIn(PROVIDERS["ollama"].model, rows["vision"]["local"])
        self.assertIn("Qwen3-4B", rows["plan"]["local"])
        speech = next(row for row in bk.model_routing() if row["job"].startswith("Speech"))
        self.assertEqual(set(speech["sides"].values()), {"local"})
        voice = next(row for row in bk.model_routing() if "voice-over" in row["job"])
        self.assertEqual(voice["sides"]["local"], "none")


class PageTests(unittest.TestCase):
    def test_the_page_lists_every_tool_word_platform_and_model_job(self):
        import ui_theme
        page = bk.capabilities_html()
        for command_id in bk.registered_commands():
            self.assertIn(f"<code>{command_id}</code>", page)
        for concept in bk.glossary()["concepts"]:
            self.assertIn(concept["term"].replace("'", "&#x27;"), page)
        for platform in bk.platforms().values():
            self.assertIn(platform["title"], page)
        self.assertIn("Which AI does which job", page)
        self.assertIn("Menu commands", page)
        self.assertIn(ui_theme.TOKENS["surface.window"], page)
        self.assertNotIn("Not yet described", page)
        with tempfile.TemporaryDirectory() as folder:
            path = bk.write_capabilities_page(folder)
            self.assertEqual(path.read_text(encoding="utf-8"), page)


class HelpMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-brain-")
        from main_window import MainWindow
        cls.window = MainWindow(data_dir=Path(cls.temporary.name) / "data", offer_recovery=False)

    @classmethod
    def tearDownClass(cls):
        cls.window.editor.mark_saved()
        cls.window.close()
        cls.window.deleteLater()
        cls.app.processEvents()
        cls.temporary.cleanup()

    def test_help_what_cutroom_can_do_writes_and_opens_the_page(self):
        from PySide6.QtGui import QDesktopServices
        from ui_command_catalog import UI_COMMANDS
        self.assertIn("what_cutroom_can_do", UI_COMMANDS)
        help_menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "Help")
        action = next(item for item in help_menu.actions() if item.text() == "What Cutroom Can Do")
        opened = []
        with mock.patch.object(QDesktopServices, "openUrl", side_effect=lambda url: opened.append(url) or True):
            action.trigger()
        page = Path(self.temporary.name) / "data" / "HELP" / "what-cutroom-can-do.html"
        self.assertTrue(page.is_file())
        self.assertEqual(Path(opened[0].toLocalFile()), page)
        self.assertIn("What Cutroom Can Do", page.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
