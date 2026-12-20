"""The one dated model and price table (model_catalog; the deep research of 13 November 2026, rank 3): every row
dated with its source, the stop dates and their replacements, prices by date, the newest working model among the
ids a key lists, and the owner's saved choices with a retired model replaced. No network, no Qt."""

import json
from pathlib import Path
import re
import tempfile
import unittest

import model_catalog
from model_catalog import current, find, migrate_choices, migrate_settings_file, pick_newest, price

TODAY = "2026-11-13"


class TableTests(unittest.TestCase):
    def test_every_row_is_dated_with_its_source_and_a_known_kind_and_unit(self):
        seen = set()
        for row in model_catalog.CATALOG:
            self.assertIn(row.kind, model_catalog.KINDS, row.id)
            self.assertRegex(row.read, r"^\d{4}-\d{2}-\d{2}$", row.id)
            self.assertLessEqual(row.read, model_catalog.CHECKED, row.id)
            self.assertTrue(row.source.startswith("https://"), row.id)
            self.assertNotIn((row.provider, row.id), seen, "one row per model")
            seen.add((row.provider, row.id))
            for unit, value in row.units:
                self.assertIn(unit, model_catalog.UNITS, row.id)
                self.assertGreater(value, 0, row.id)
            if row.retired:
                self.assertRegex(row.retired, r"^\d{4}-\d{2}-\d{2}$")
                self.assertIsNotNone(find(row.replacement), f"{row.id}: its replacement is in the table")
            for change in row.changes:
                self.assertGreater(change.date, row.read, f"{row.id}: a change comes after the reading")
        for provider in {row.provider for row in model_catalog.CATALOG}:
            self.assertIn(provider, model_catalog.SOURCES)

    def test_the_retirements_the_research_found(self):
        stops = {item["id"]: (item["retired"], item["replacement"]) for item in model_catalog.retirements(TODAY)}
        self.assertEqual(stops["sora-2"], ("2026-09-24", "gemini-omni-1.2-flash"))
        self.assertEqual(stops["veo-3.1"], ("2026-10-22", "gemini-omni-1.2-flash"))
        self.assertEqual(stops["imagen-4"], ("2026-08-17", "gemini-nano-banana-2.1"))
        self.assertEqual(stops["gemini-omni-1.1-flash"], ("2026-12-03", "gemini-omni-1.2-flash"))
        self.assertEqual(stops["gemini-2.5-flash-image"], ("2027-03-15", "gemini-nano-banana-2.1"))
        listed = model_catalog.retirements(TODAY)
        self.assertEqual([item["id"] for item in listed][:3], ["imagen-4", "sora-2", "veo-3.1"], "oldest first")
        self.assertTrue(listed[0]["stopped"])
        self.assertIn("stopped working on 17 August 2026", listed[0]["words"])
        omni = next(item for item in listed if item["id"] == "gemini-omni-1.1-flash")
        self.assertFalse(omni["stopped"])
        self.assertIn("stops working on 3 December 2026", omni["words"])

    def test_find_takes_snapshots_and_families(self):
        self.assertEqual(find("models/imagen-4.0-ultra-generate-001").id, "imagen-4")
        self.assertEqual(find("veo-3.1-fast-generate-preview").id, "veo-3.1")
        self.assertEqual(find("sora-2-pro").id, "sora-2")
        self.assertEqual(find("claude-opus-4-6-20260101").id, "claude-opus-4-6")
        self.assertEqual(find("GEMINI-3.8-FLASH").id, "gemini-3.8-flash")
        self.assertIsNone(find("qwen3:4b"))
        self.assertIsNone(find(""))
        self.assertIsNone(find("gemini-3.8-flash", "openai"), "only the provider's own rows")


class CurrentAndPriceTests(unittest.TestCase):
    def test_current_gives_the_replacement_with_a_plain_sentence(self):
        row, words = current("gemini-3.8-flash", TODAY)
        self.assertEqual((row.id, words), ("gemini-3.8-flash", ""))
        row, words = current("imagen-4.0-generate-001", TODAY)
        self.assertEqual(row.id, "gemini-nano-banana-2.1")
        self.assertEqual(words, "imagen-4.0-generate-001 stopped working on 17 August 2026; Cutroom uses "
                                "gemini-nano-banana-2.1 instead.")
        row, words = current("veo-3.1-generate-preview", TODAY)
        self.assertEqual(row.id, "gemini-omni-1.2-flash")
        row, words = current("gemini-omni-1.1-flash", TODAY)
        self.assertEqual(row.id, "gemini-omni-1.1-flash", "still working until its date")
        self.assertIn("stops working on 3 December 2026", words)
        self.assertEqual(current("gemini-omni-1.1-flash", "2026-12-03")[0].id, "gemini-omni-1.2-flash")
        row, words = current("gemini-2.5-flash-image", "2027-03-15")
        self.assertEqual(row.id, "gemini-nano-banana-2.1")
        row, words = current("someone-else-1", TODAY)
        self.assertIsNone(row)
        self.assertIn("not in Cutroom's model table", words)

    def test_a_replacement_that_stopped_too_is_followed_or_refused(self):
        catalog = model_catalog.CATALOG
        chain = (model_catalog.Model("gemini", "old-a", "image", TODAY, "https://x", retired="2026-01-01",
                                     replacement="old-b"),
                 model_catalog.Model("gemini", "old-b", "image", TODAY, "https://x", retired="2026-02-01",
                                     replacement="gemini-nano-banana-2.1"),
                 model_catalog.Model("gemini", "dead-end", "image", TODAY, "https://x", retired="2026-01-01",
                                     replacement="missing-model"))
        model_catalog.CATALOG = catalog + chain
        self.addCleanup(setattr, model_catalog, "CATALOG", catalog)
        self.assertEqual(current("old-a", TODAY)[0].id, "gemini-nano-banana-2.1")
        row, words = current("dead-end", TODAY)
        self.assertIsNone(row)
        self.assertIn("no working replacement", words)

    def test_prices_by_date_and_unit(self):
        self.assertEqual(price("gemini-3.8-flash", "input", TODAY), 0.75)
        self.assertEqual(price("gemini-3.8-flash", "output", "2027-01-01"), 7.50, "doubles on 1 January 2027")
        self.assertEqual(price("gemini-4-carbon", "input", "2026-11-30"), 2.00)
        self.assertEqual(price("gemini-4-carbon", "input", "2026-12-01"), 4.00, "doubles on 1 December 2026")
        self.assertEqual(price("gemini-nano-banana-2.1", "image", TODAY), 0.034)
        self.assertEqual(price("gemini-nano-banana-2.1", "image_4k", TODAY), 0.113)
        self.assertEqual(price("gemini-omni-1.2-flash", "second", TODAY), 0.07)
        self.assertEqual(price("gemini-3.8-flash-tts", "audio_hour", TODAY), 0.81)
        self.assertEqual(price("gemini-3.8-flash-tts", "audio_hour", "2027-01-01"), 1.62)
        self.assertEqual(price("eleven_v3", "1k_chars", TODAY), 0.08)
        self.assertEqual(price("whisper-large-v3-turbo", "audio_hour", TODAY), 0.04)
        self.assertIsNone(price("gemini-nano-banana-2.1", "input", TODAY), "not billed by tokens here")
        self.assertIsNone(price("imagen-4.0-generate-001", "image", TODAY), "stopped: nothing to buy")
        self.assertIsNone(price("unknown-model", "image", TODAY))
        change = model_catalog.next_change("gemini-3.8-flash", TODAY)
        self.assertEqual((change.date, change.input, change.output), ("2027-01-01", 1.50, 7.50))
        self.assertIsNone(model_catalog.next_change("gemini-3.8-flash", "2027-01-01"))

    def test_date_words(self):
        self.assertEqual(model_catalog.date_words("2027-01-01"), "1 January 2027")
        self.assertEqual(model_catalog.date_words("soon"), "soon")


class PickNewestTests(unittest.TestCase):
    def test_the_newest_working_model_not_the_first_listed(self):
        listed = ["models/gemini-2.5-flash-image", "models/gemini-3.1-flash-image",
                  "models/gemini-nano-banana-2.1", "models/imagen-4.0-generate-001"]
        self.assertEqual(pick_newest("image", listed, TODAY), "gemini-nano-banana-2.1")
        self.assertEqual(pick_newest("image", listed[:2], TODAY), "gemini-3.1-flash-image",
                         "one with no stop date before one that stops")
        self.assertEqual(pick_newest("image", ["gemini-2.5-flash-image"], TODAY), "gemini-2.5-flash-image",
                         "still working until 15 March 2027")
        self.assertEqual(pick_newest("image", ["gemini-2.5-flash-image"], "2027-03-15"), "")

    def test_a_retired_id_is_never_chosen(self):
        self.assertEqual(pick_newest("image", ["imagen-4.0-generate-001", "imagen-4.0-fast-generate-001"], TODAY),
                         "")
        self.assertEqual(pick_newest("video", ["veo-3.1-generate-preview", "veo-3.1-fast-generate-preview"],
                                     TODAY), "")
        self.assertEqual(pick_newest("video", ["veo-3.1-generate-preview", "gemini-omni-1.2-flash"], TODAY),
                         "gemini-omni-1.2-flash")
        self.assertEqual(pick_newest("video", ["sora-2"], TODAY), "")

    def test_ids_the_table_does_not_know(self):
        self.assertEqual(pick_newest("image", ["gemini-2.0-image-x", "gemini-3.0-image-x"], TODAY),
                         "gemini-3.0-image-x", "the highest version number")
        self.assertEqual(pick_newest("image", ["gemini-9-image", "gemini-nano-banana-2.1"], TODAY),
                         "gemini-nano-banana-2.1", "a priced row first")
        self.assertEqual(pick_newest("video", ["veo-3.0-generate-001"], TODAY), "veo-3.0-generate-001")
        self.assertEqual(pick_newest("image", ["gemini-2.5-flash"], TODAY), "", "a text model is not a picture model")
        self.assertEqual(pick_newest("image", [], TODAY), "")


class SavedChoiceTests(unittest.TestCase):
    SETTINGS = {"tasks": {"plan": {"provider": "gemini", "model": "gemini-3.8-flash", "endpoint": ""},
                          "voice": {"provider": "gemini", "model": "gemini-2.5-flash-preview-tts", "endpoint": ""},
                          "clips": {"provider": "openai", "model": "sora-2", "endpoint": ""},
                          "local": {"provider": "ollama", "model": "imagen-4", "endpoint": ""}},
                "sides": {"paid": {"provider": "gemini", "model": "gemini-2.5-flash-preview-tts"}},
                "other": 1}

    def test_a_retired_saved_model_is_replaced_with_a_sentence(self):
        changed, messages = migrate_choices(self.SETTINGS, "2026-11-20")
        self.assertEqual(changed["tasks"]["voice"]["model"], "gemini-3.8-flash-tts")
        self.assertEqual(changed["sides"]["paid"]["model"], "gemini-3.8-flash-tts")
        self.assertEqual(changed["tasks"]["plan"], self.SETTINGS["tasks"]["plan"])
        self.assertEqual(changed["tasks"]["clips"]["model"], "sora-2", "no replacement at the same provider")
        self.assertEqual(changed["tasks"]["local"]["model"], "imagen-4", "a model on this PC is never touched")
        self.assertEqual(changed["other"], 1)
        self.assertEqual(self.SETTINGS["tasks"]["voice"]["model"], "gemini-2.5-flash-preview-tts", "input kept")
        self.assertEqual(len(messages), 2)
        self.assertIn("stopped working on 17 November 2026; Cutroom now uses gemini-3.8-flash-tts", messages[0])
        self.assertIn("choose another one in Model Settings", messages[1])
        before, words = migrate_choices(self.SETTINGS, TODAY)
        self.assertEqual(before, self.SETTINGS, "before the TTS stop date nothing changes")
        self.assertEqual(len(words), 1, "Sora 2 had already stopped")
        self.assertEqual(migrate_choices("not a dict"), ({}, []))

    def test_the_settings_file_is_rewritten_only_when_something_changed(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(migrate_settings_file(folder, TODAY), [], "no file: nothing")
            path = Path(folder) / "ai" / "settings.json"
            path.parent.mkdir()
            path.write_text(json.dumps(self.SETTINGS), encoding="utf-8")
            stamp = path.stat().st_mtime_ns
            self.assertEqual(len(migrate_settings_file(folder, TODAY)), 1, "Sora 2: choose another")
            self.assertEqual(path.stat().st_mtime_ns, stamp, "unchanged: not written")
            messages = migrate_settings_file(folder, "2026-11-20")
            self.assertEqual(len(messages), 2)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["tasks"]["voice"]["model"], "gemini-3.8-flash-tts")
            self.assertEqual(migrate_settings_file(folder, "2026-11-20"), [m for m in messages if "choose" in m])
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(migrate_settings_file(folder, TODAY), [])


class PlainWordsTests(unittest.TestCase):
    def test_sentences_are_short_lines_of_plain_text(self):
        source = Path(model_catalog.__file__).read_text(encoding="utf-8")
        self.assertTrue(all(len(line) <= 120 for line in source.splitlines()))
        self.assertIsNone(re.search(r"[^\x00-\x7f]", source), "plain ASCII")


if __name__ == "__main__":
    unittest.main()
