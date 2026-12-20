"""The owner's rules and memories are never wiped silently by a damaged file (safe_json_store.py; architecture audit
report 11, finding P-M1, 17 Nov 2026)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import safe_json_store
from rules_engine import RuleStore
from vidu_memory import MemoryStore


def _valid(data) -> bool:
    return isinstance(data, dict) and data.get("format") == 1


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-safe-store-")
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "store.json"

    def test_backups_roll_and_the_oldest_drops(self):
        for value in range(5):
            safe_json_store.write_store(self.path, {"format": 1, "value": value})
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["value"], 4)
        for index, value in ((1, 3), (2, 2), (3, 1)):
            backup = safe_json_store.backup_path(self.path, index)
            self.assertEqual(json.loads(backup.read_text(encoding="utf-8"))["value"], value)
        self.assertFalse(safe_json_store.backup_path(self.path, 4).exists())

    def test_a_damaged_file_is_kept_aside_and_the_last_good_copy_restored(self):
        safe_json_store.write_store(self.path, {"format": 1, "value": "old"})
        safe_json_store.write_store(self.path, {"format": 1, "value": "new"})
        self.path.write_text('{"format": 1, "value": "ne', encoding="utf-8")  # A save cut off by a power-off.
        with self.assertLogs("cutroom", "WARNING"):
            data = safe_json_store.read_store(self.path, _valid, dict)
        self.assertEqual(data["value"], "old")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["value"], "old")
        aside = list(Path(self.temporary.name).glob("store.damaged-*.json"))
        self.assertEqual(len(aside), 1)
        self.assertIn('"value": "ne', aside[0].read_text(encoding="utf-8"))

    def test_with_no_good_backup_the_store_is_empty_but_the_damaged_file_is_never_overwritten(self):
        self.path.write_text("not json at all", encoding="utf-8")
        with self.assertLogs("cutroom", "WARNING"):
            self.assertEqual(safe_json_store.read_store(self.path, _valid, lambda: {"format": 1}), {"format": 1})
        self.assertFalse(self.path.exists(), "the damaged file is moved aside, not left to be saved over")
        aside = list(Path(self.temporary.name).glob("store.damaged-*.json"))
        self.assertEqual([path.read_text(encoding="utf-8") for path in aside], ["not json at all"])

    def test_damaged_twice_in_one_second_keeps_both_damaged_copies(self):
        stamp = "20261121-120000"
        with mock.patch.object(safe_json_store.time, "strftime", return_value=stamp):
            for text in ("first damage", "second damage"):
                self.path.write_text(text, encoding="utf-8")
                with self.assertLogs("cutroom", "WARNING"):
                    safe_json_store.read_store(self.path, _valid, lambda: {"format": 1})
        aside = sorted(Path(self.temporary.name).glob("store.damaged-*.json"))
        self.assertEqual(sorted(path.read_text(encoding="utf-8") for path in aside),
                         ["first damage", "second damage"], "Neither damaged copy is lost")

    def test_a_missing_file_is_simply_empty(self):
        self.assertEqual(safe_json_store.read_store(self.path, _valid, lambda: {"format": 1}), {"format": 1})


class OwnerStoresTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-safe-store-")
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name) / "vidu"

    def test_damaged_rules_come_back_from_the_backup_with_the_owners_changes(self):
        store = RuleStore(self.folder)
        first, second = [rule.id for rule in store.rules()][:2]
        store.delete(first)  # The owner's change ...
        store.delete(second)  # ... and a later one, so the newest backup holds the first.
        store.path.write_text('{"format": ', encoding="utf-8")
        with self.assertLogs("cutroom", "WARNING"):
            ids = [rule.id for rule in RuleStore(self.folder).rules()]
        self.assertNotIn(first, ids, "a damaged rules.json must not bring every starter rule back")
        self.assertTrue(list(self.folder.glob("rules.damaged-*.json")))

    def test_damaged_memories_come_back_from_the_backup(self):
        store = MemoryStore(self.folder)
        store.add({"id": "", "kind": "dislike", "text": "Never zoom on Arabic quotations.", "tags": []})
        store.add({"id": "", "kind": "preference", "text": "Calm titles.", "tags": []})
        store.path.write_text("{", encoding="utf-8")
        with self.assertLogs("cutroom", "WARNING"):
            texts = [memory.text for memory in MemoryStore(self.folder).items()]
        self.assertIn("Never zoom on Arabic quotations.", texts)
        self.assertTrue(list(self.folder.glob("memory.damaged-*.json")))


if __name__ == "__main__":
    unittest.main()
