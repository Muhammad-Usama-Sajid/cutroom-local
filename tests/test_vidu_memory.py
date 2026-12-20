"""Vidu's memory (order of work step 10, Phase A; owner's Build Addendum r3 section 2.4): the store with history and
rollback, one memory per right spelling, remembered spellings applied to text, caption cues and word timings (timings
stay aligned), retrieval by tags and meaning with a small limit, what a plan is told, a caption edit recognised as a
spelling correction, and export / import. Nothing leaves the PC: it is all files in one folder."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import vidu_memory
from vidu_memory import Memory, MemoryError_, MemoryStore, find_spelling_correction, spell_words


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-memory-")
        self.store = MemoryStore(Path(self.temporary.name) / "vidu")

    def tearDown(self):
        self.temporary.cleanup()

    def test_memories_are_validated_and_spellings_merge_per_right_spelling(self):
        for bad in ({"kind": "wish", "text": "x"}, {"kind": "note", "text": ""},
                    {"kind": "spelling", "text": "x", "data": {"right": "A"}},
                    {"kind": "spelling", "text": "x", "data": {"right": "A", "wrong": ["a"]}},
                    {"kind": "person", "text": "x", "data": {}},
                    {"kind": "note", "text": "x", "scope": {"type": "channel"}},
                    {"kind": "note", "text": "x", "source": "model"}):
            with self.subTest(bad=bad), self.assertRaises(MemoryError_):
                self.store.add({"id": "", **bad})
        first = self.store.remember_spelling("Jinah", "Jinnah", evidence="caption at 00:12")
        self.assertTrue(first.id.startswith("mem-"))
        self.assertEqual((first.source, first.version, first.data["wrong"]), ("correction", 1, ["Jinah"]))
        merged = self.store.remember_spelling("Jinna", "jinnah")
        self.assertEqual(merged.id, first.id, "One memory per right spelling")
        self.assertEqual((merged.version, merged.data["wrong"]), (2, ["Jinah", "Jinna"]))
        self.assertIn("'Jinna'", merged.text)
        self.assertIs(self.store.remember_spelling("jinah", "Jinnah").version, 2, "Known already: nothing changes")
        self.assertEqual(len(self.store.items()), 1)
        self.assertEqual([m.version for m in self.store.history(first.id)], [1])

    def test_update_delete_history_and_rollback(self):
        note = self.store.add({"id": "", "kind": "dislike", "text": "Never zoom on Arabic quotations.",
                               "tags": ["zoom"], "source": "remember"})
        changed = self.store.update(note.id, {"text": "Never zoom on quotations.", "enabled": False})
        self.assertEqual((changed.version, changed.enabled), (2, False))
        with self.assertRaises(MemoryError_):
            self.store.update(note.id, {"source": "import"})
        self.assertIs(self.store.update(note.id, {"text": "Never zoom on quotations."}).version, 2)
        back = self.store.rollback(note.id, 1)
        self.assertEqual((back.version, back.text, back.enabled), (3, "Never zoom on Arabic quotations.", True))
        self.assertEqual([m.version for m in self.store.history(note.id)], [1, 2])
        self.store.delete(note.id)
        self.assertEqual(self.store.items(), [])
        with self.assertRaises(MemoryError_):
            self.store.get(note.id)
        restored = self.store.rollback(note.id, 3)
        self.assertEqual((restored.id, restored.text), (note.id, "Never zoom on Arabic quotations."))
        self.assertEqual(len(self.store.items()), 1)
        self.store.record_use([note.id, "nobody"])
        self.assertEqual(self.store.get(note.id).uses, 1)
        self.assertTrue(self.store.get(note.id).last_used)

    def test_spellings_apply_to_text_cues_and_word_timings_with_timings_kept(self):
        self.store.remember_spelling("Jinah", "Jinnah")
        self.store.remember_spelling("Mohammad Ali Jinah", "Muhammad Ali Jinnah")
        self.store.remember_spelling("Dr Ahmad", "Dr. Ahmed Khan")
        text, used = self.store.spell("jinah met Mohammad  Ali Jinah; Jinahs stayed.")
        self.assertEqual(text, "Jinnah met Muhammad Ali Jinnah; Jinahs stayed.", "Whole words only, any case")
        self.assertEqual(len(used), 2)
        self.assertEqual(self.store.spell("nothing here"), ("nothing here", []))
        cues = [[0, 2000, "Mohammad Ali Jinah spoke", [[0, 500, "Mohammad"], [500, 1000, "Ali"], [1000, 1500, "Jinah"],
                                                      [1500, 2000, "spoke"]]],
                [2000, 3000, "with Dr Ahmad", [[2000, 2300, "with"], [2300, 2600, "Dr"], [2600, 3000, "Ahmad"]]],
                [3000, 4000, "plain cue"]]
        spelled, used = self.store.spell_cues(cues)
        self.assertEqual(spelled[0][2], "Muhammad Ali Jinnah spoke")
        self.assertEqual(spelled[0][3], [[0, 500, "Muhammad"], [500, 1000, "Ali"], [1000, 1500, "Jinnah"],
                                         [1500, 2000, "spoke"]], "Same number of words: each keeps its time")
        self.assertEqual(spelled[1][2], "with Dr. Ahmed Khan")
        self.assertEqual(spelled[1][3], [[2000, 2300, "with"], [2300, 2533, "Dr."], [2533, 2767, "Ahmed"],
                                         [2767, 3000, "Khan"]], "More words: the span is shared evenly")
        self.assertEqual(spelled[2], (3000, 4000, "plain cue"))
        self.assertEqual(len(used), 2)
        words, used_words = spell_words([[0, 500, "Mohammad"], [500, 1000, "Ali"], [1000, 1500, "Jinah."],
                                         [1500, 2000, "spoke"]], self.store.spellings())
        self.assertEqual(words, [[0, 500, "Muhammad"], [500, 1000, "Ali"], [1000, 1500, "Jinnah."], [1500, 2000, "spoke"]],
                         "Punctuation stays on the word")
        self.assertEqual(len(used_words), 1)
        self.assertEqual(spell_words([], self.store.spellings()), ([], []))

    def test_retrieval_ranks_what_the_project_needs_within_the_limit_and_scope(self):
        spelling = self.store.remember_spelling("Jinah", "Jinnah")
        person = self.store.add({"id": "", "kind": "person", "text": "Dr. Ahmed - cardiologist",
                                 "data": {"name": "Dr. Ahmed", "title": "Cardiologist"}, "tags": ["lower thirds"]})
        dislike = self.store.add({"id": "", "kind": "dislike", "text": "Never zoom on Arabic quotations.",
                                 "tags": ["cutting", "zoom"]})
        other = self.store.add({"id": "", "kind": "note", "text": "This project uses the blue look.",
                                "scope": {"type": "project", "value": "proj-other"}})
        mine = self.store.add({"id": "", "kind": "note", "text": "This project uses the red look.",
                               "scope": {"type": "project", "value": "proj-1"}})
        off = self.store.add({"id": "", "kind": "term", "text": "Bayan means a talk.", "enabled": False})
        found = self.store.relevant("Clean a talk: today Jinah visited and we talk about Dr. Ahmed", tags=["cutting"],
                                    project_id="proj-1")
        ids = [memory.id for memory in found]
        self.assertEqual(ids[0], spelling.id, "A spelling the project needs comes first")
        self.assertIn(person.id, ids)
        self.assertIn(dislike.id, ids)
        self.assertNotIn(other.id, ids, "Another project's memory")
        self.assertNotIn(off.id, ids, "Switched off")
        self.assertIn(mine.id, ids)
        self.assertEqual(len(self.store.relevant("Jinah Dr. Ahmed zoom", limit=2)), 2)
        self.assertEqual(self.store.names("proj-1"), ["Jinnah", "Dr. Ahmed"])
        text = vidu_memory.prompt_text(found[:3])
        self.assertIn(f"[{spelling.id}] Always write 'Jinnah' (never 'Jinah')", text)
        self.assertIn("Dr. Ahmed - Cardiologist (for lower thirds)", text)
        self.assertEqual(vidu_memory.prompt_text([]), "")

    def test_export_and_import_keep_the_newest_version(self):
        memory = self.store.remember_spelling("Jinah", "Jinnah")
        path = Path(self.temporary.name) / "memory-export.json"
        self.assertEqual(self.store.export(path), 1)
        other = MemoryStore(Path(self.temporary.name) / "other")
        self.assertEqual(other.import_(path), 1)
        self.assertEqual(other.get(memory.id).data["wrong"], ["Jinah"])
        other.update(memory.id, {"text": "Spell it Jinnah (edited here)."})
        self.assertEqual(other.import_(path), 0, "An older copy never overwrites a newer memory")
        self.assertEqual(other.get(memory.id).text, "Spell it Jinnah (edited here).")
        with self.assertRaises(MemoryError_):
            other.import_(Path(self.temporary.name) / "missing.json")
        bad = Path(self.temporary.name) / "bad.json"
        bad.write_text('{"kind": "something-else"}', encoding="utf-8")
        with self.assertRaises(MemoryError_):
            other.import_(bad)


class SpellingCorrectionTests(unittest.TestCase):
    def test_a_small_edit_of_a_name_is_a_spelling_correction(self):
        self.assertEqual(find_spelling_correction("We met Mohammad Ali Jinah today.", "We met Muhammad Ali Jinnah today."),
                         ("Mohammad Ali Jinah", "Muhammad Ali Jinnah"))
        self.assertEqual(find_spelling_correction("Jinah said", "Jinnah said"), ("Jinah", "Jinnah"))
        self.assertEqual(find_spelling_correction("Jinah, said", "Jinnah, said"), ("Jinah", "Jinnah"))
        self.assertIsNone(find_spelling_correction("the same words", "the same words"))
        self.assertIsNone(find_spelling_correction("jinah said", "Jinah said"), "Case only")
        self.assertIsNone(find_spelling_correction("Jinah said", "Jinah said."), "Punctuation only")
        self.assertIsNone(find_spelling_correction("the cat sat", "the dog sat"), "A different word")
        self.assertIsNone(find_spelling_correction("one two three", "a whole new sentence here"))
        self.assertIsNone(find_spelling_correction("one two", "one two three"), "Words added, nothing replaced")
        self.assertIsNone(find_spelling_correction("a b c d e f", "x y z w v u"))


if __name__ == "__main__":
    unittest.main()
