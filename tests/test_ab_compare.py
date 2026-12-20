"""The A/B compare dialog (docs/PHASE_C_SKILLS.md section 4; order of work step 15): the pairs of
benchmarks/phase_c_ab.py side by side without saying which side is which, the owner's choice per pair recorded in
<data>/ab_choices.json (A / B / about the same, and which variant that was), the gate's count, a choice that belongs
to the run it was made on, and show_ab_compare for the main window's menu."""

import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QMainWindow

import ab_compare


def side(variant_checks: int, findings: int, still: str = "") -> dict:
    checks = [{"name": f"Check {number}", "passed": number < variant_checks, "detail": ""} for number in range(4)]
    return {"variant": "", "summary": "plan", "still": still, "findings": [f"Problem {n}" for n in range(findings)],
            "checks": checks, "steps": [],
            "scores": {"findings_left": findings, "steps": 3, "failed_steps": 0, "own_fixes": 1, "seconds": 2.5,
                       "requests": 1, "checks_passed": variant_checks, "checks_total": 4}}


def write_pair(folder: Path, pair_id: str, order: tuple, *, kind="skill", run="2026-11-07 12:00:00") -> dict:
    """A pair folder as benchmarks/phase_c_ab.py writes it: pair.json, A.txt, B.txt, A.jpg (B has no still)."""
    target = folder / pair_id
    target.mkdir(parents=True)
    picture = QImage(64, 36, QImage.Format.Format_RGB32)
    picture.fill(QColor("#336699"))
    picture.save(str(target / "A.jpg"))
    favoured = "skill on" if kind == "skill" else "team"
    pair = {"id": pair_id, "run": run, "kind": kind, "skill": "bayan-etiquette", "skill_name": "Bayan etiquette",
            "task": "bayan-patience", "goal": "clean_talk", "about": "An Urdu Bayan.", "question": "Which is better?",
            "order": {"A": order[0], "B": order[1]}, "favoured": favoured,
            "favoured_side": "A" if order[0] == favoured else "B", "proxy": "B",
            "sides": {"A": side(1, 2, "A.jpg"), "B": side(4, 0)}}
    (target / "pair.json").write_text(json.dumps(pair), encoding="utf-8")
    for letter in "AB":
        (target / f"{letter}.txt").write_text(f"The plan of {letter}\n1. timeline.extract_many", encoding="utf-8")
    return pair


class CompareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ab-compare-")
        root = Path(self.temporary.name)
        self.data, self.pairs = root / "data", root / "pairs"
        write_pair(self.pairs, "bayan-patience-skill", ("skill off", "skill on"))
        write_pair(self.pairs, "bayan-patience-team", ("team", "single planner"), kind="team")
        (self.pairs / "not-a-pair").mkdir()
        (self.pairs / "not-a-pair" / "pair.json").write_text("{broken", encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def dialog(self):
        dialog = ab_compare.ABCompareDialog(self.data, self.pairs)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_pairs_are_shown_side_by_side_without_saying_which_side_is_which(self):
        dialog = self.dialog()
        self.assertEqual(dialog.list.count(), 2, "The unreadable pair.json is left out")
        self.assertEqual(dialog.current()["id"], "bayan-patience-skill")
        a, b = dialog.views["A"], dialog.views["B"]
        self.assertEqual((a.title.text(), b.title.text()), ("<b>A</b>", "<b>B</b>"))
        self.assertFalse(a.still.pixmap().isNull(), "A's still is shown")
        self.assertEqual(b.still.text(), "No still")
        self.assertIn("The plan of A", a.plan.toPlainText())
        self.assertIn("Findings left: 2", a.scores.text())
        self.assertNotIn("Skill checks", a.scores.text(), "The skill's own checks would give the side away")
        self.assertNotIn("skill on", dialog.result.text())
        self.assertIn("0 of 2 pairs chosen", dialog.summary.text())

    def test_a_choice_is_recorded_with_its_variant_and_the_sides_are_revealed(self):
        dialog = self.dialog()
        entry = dialog.choose("B")
        self.assertEqual((entry["choice"], entry["preferred"], entry["favoured"]), ("B", "skill on", True))
        stored = json.loads((self.data / ab_compare.CHOICES_FILE).read_text(encoding="utf-8"))
        self.assertEqual(stored["pairs"]["bayan-patience-skill"]["preferred"], "skill on")
        self.assertEqual(stored["pairs"]["bayan-patience-skill"]["run"], "2026-11-07 12:00:00")
        self.assertEqual(dialog.views["A"].title.text(), "<b>A</b> - skill off")
        self.assertIn("A was skill off, B was skill on", dialog.result.text())
        self.assertIn("Skill checks: 4 of 4", dialog.views["B"].scores.text())
        self.assertTrue(dialog.list.item(0).text().startswith("(chosen)"))
        self.assertIn("1 of 2 pairs chosen: the skill on / the team preferred in 1", dialog.summary.text())
        dialog.next_unchosen()
        self.assertEqual(dialog.current()["id"], "bayan-patience-team")
        entry = dialog.choose("A")
        self.assertEqual((entry["preferred"], entry["favoured"]), ("team", True))
        self.assertIn("The gate is met", dialog.summary.text())
        again = self.dialog()  # Reopened: the choices are still there, and both pairs show their variants.
        self.assertIn("2 of 2 pairs chosen", again.summary.text())
        self.assertEqual(again.views["B"].title.text(), "<b>B</b> - skill on")

    def test_same_other_side_and_clearing_count_against_the_gate(self):
        dialog = self.dialog()
        self.assertEqual(dialog.choose("A")["favoured"], False)
        dialog.list.setCurrentRow(1)
        self.assertIsNone(dialog.choose("same")["favoured"])
        summary = ab_compare.ChoiceStore(self.data).summary(ab_compare.load_pairs(self.pairs))
        self.assertEqual((summary["chosen"], summary["favoured"], summary["other"], summary["same"],
                          summary["gate_met"]), (2, 0, 1, 1, False))
        self.assertIn("The gate is not met", dialog.summary.text())
        dialog._clear()
        self.assertIn("1 of 2 pairs chosen", dialog.summary.text())
        with self.assertRaises(ValueError):
            ab_compare.ChoiceStore(self.data).choose(dialog.current(), "C")

    def test_a_choice_belongs_to_the_run_it_was_made_on(self):
        store = ab_compare.ChoiceStore(self.data)
        pair = ab_compare.load_pairs(self.pairs)[0]
        store.choose(pair, "B")
        self.assertIsNotNone(store.choice(pair))
        rerun = dict(pair, run="2026-11-08 09:00:00")  # The harness ran again: new plans, new stills.
        self.assertIsNone(store.choice(rerun))
        self.assertEqual(store.summary([rerun])["chosen"], 0)

    def test_an_empty_folder_says_how_to_make_pairs(self):
        empty = Path(self.temporary.name) / "empty"
        dialog = ab_compare.ABCompareDialog(self.data, empty)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.list.count(), 0)
        self.assertIn("benchmarks/phase_c_ab.py", dialog.summary.text())
        self.assertFalse(dialog.choice_buttons["A"].isEnabled())
        self.assertIsNone(dialog.choose("A"))

    def test_show_ab_compare_opens_one_dialog_for_the_window_and_remembers_the_folder(self):
        window = QMainWindow()
        window.data_dir = self.data
        self.addCleanup(window.deleteLater)
        dialog = ab_compare.show_ab_compare(window, self.pairs)
        self.assertTrue(dialog.isVisible())
        self.assertIs(dialog.parent(), window)
        self.assertIs(ab_compare.show_ab_compare(window), dialog, "A second call brings the same dialog forward")
        dialog.close()
        ab_compare.ChoiceStore(self.data).set_folder(self.pairs)
        remembered = ab_compare.ABCompareDialog(self.data)
        self.addCleanup(remembered.deleteLater)
        self.assertEqual(remembered.folder, self.pairs)


if __name__ == "__main__":
    unittest.main()
