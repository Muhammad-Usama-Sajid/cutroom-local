"""Approval data, protected source edits, and the gated Review First dialogs."""

from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

from auto_edit_review import DraftReviewDialog, ProtectedRangesDialog
from edit_plan import AutoEditPlan, RangeDecision, plan_from_dict
from planner import apply_draft_review, draft_from_source
from project import Editor, Project, Source
from project_store import RecoveryStore, load_project, save_new_project


def source_fixture():
    # resolve(), as Editor.add_source and load_project write paths: absolute() keeps the launch folder's spelling
    # (some shells give a lowercase drive letter), and the saved-then-loaded project then differed by "c:" / "C:".
    return Source("review-source", str(Path("review-source.mp4").resolve()), "Review source",
                  "Video", 6000, True, True, 160, 90, 10.0)


class ReviewDataTests(unittest.TestCase):
    def test_source_protection_is_transactional_and_old_projects_default_empty(self):
        editor = Editor()
        source_id = editor.add_source(source_fixture())
        before = editor.project.to_dict()
        editor.set_source_protected_ranges(source_id, [(123, 2345)])
        self.assertEqual(editor.project.source(source_id).protected_ranges, [[123, 2345]])
        after = editor.project.to_dict()
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)
        editor.redo()
        self.assertEqual(editor.project.to_dict(), after)
        for bad in ([[-1, 100]], [[0, 6001]], [[False, 100]], [[100, 100]]):
            with self.assertRaises(ValueError):
                editor.set_source_protected_ranges(source_id, bad)
            self.assertEqual(editor.project.to_dict(), after)
        old = deepcopy(before)
        old.pop("auto_edit_plan")
        old["sources"][0].pop("protected_ranges")
        for version in (1, 2):
            old["schema_version"] = version
            loaded = Project.from_dict(old)
            self.assertIsNone(loaded.auto_edit_plan)
            self.assertEqual(loaded.sources[0].protected_ranges, [])

    def test_review_approval_and_rejection_persist_without_changing_input(self):
        source = source_fixture()
        source.protected_ranges = [[500, 1500]]
        draft = draft_from_source("Review", source, [(0, 2000), (4000, 6000)])
        before = draft.to_dict()
        plan = AutoEditPlan(source.id, source.duration_ms, [
            RangeDecision(0, 2000, True, "Keep the quotation."),
            RangeDecision(4000, 6000, False, "Reviewer rejected suggestion."),
        ], deepcopy(source.protected_ranges))
        result = apply_draft_review(draft, plan)
        self.assertEqual(result.duration_ms, 2000)
        self.assertEqual(len(result.clips), 1)
        self.assertEqual(draft.to_dict(), before)
        with tempfile.TemporaryDirectory(prefix="cutroom_review_save_") as folder:
            target = Path(folder) / "review.cutroom.json"
            save_new_project(result, target)
            loaded = load_project(target)
            self.assertEqual(loaded.to_dict(), result.to_dict())
            self.assertFalse(loaded.auto_edit_plan.decisions[1].accepted)
            self.assertEqual(loaded.sources[0].protected_ranges, [[500, 1500]])
            recovery = RecoveryStore(Path(folder) / "recovery")
            recovered, _ = recovery.load_snapshot(recovery.snapshot(result, None))
            self.assertEqual(recovered.to_dict(), result.to_dict())
        # Approval is historical, not a lock on explicit later manual editing.
        editor = Editor(result)
        editor.trim_clip(result.clips[0].id, 1000, 2000)
        self.assertEqual(editor.project.auto_edit_plan.decisions[0].start_ms, 0)
        editor.undo()
        self.assertEqual(editor.project.to_dict(), result.to_dict())

    def test_damaged_approval_records_are_rejected(self):
        base = asdict(AutoEditPlan("review-source", 6000, [RangeDecision(0, 2000)], [[500, 1500]]))
        self.assertEqual(plan_from_dict(json.loads(json.dumps(base))).accepted_ranges(), [(0, 2000)])
        edits = [
            lambda data: data.update(schema_version=True),
            lambda data: data.update(schema_version=2),
            lambda data: data.update(task="unknown"),
            lambda data: data.update(analyzer="cloud"),
            lambda data: data.update(decisions=[]),
            lambda data: data["decisions"][0].update(accepted=1),
            lambda data: data["decisions"][0].update(start_ms=-1),
            lambda data: data["decisions"][0].update(reason=""),
            lambda data: data.update(protected_ranges=[[1000, 3000]]),
            lambda data: data.update(extra="unsupported"),
        ]
        for change in edits:
            data = deepcopy(base)
            change(data)
            with self.subTest(data=data), self.assertRaises(ValueError):
                plan_from_dict(data)

    def test_review_must_belong_to_the_same_source(self):
        draft = draft_from_source("Review", source_fixture(), [(0, 2000)])
        bad = AutoEditPlan("another-source", 6000, [RangeDecision(0, 2000)], [])
        with self.assertRaisesRegex(ValueError, "source"):
            apply_draft_review(draft, bad)


class ReviewDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, source=None):
        source = source or source_fixture()
        draft = draft_from_source("Review", source, [(0, 2000), (4000, 6000)])
        dialog = DraftReviewDialog(draft, "Local analysis")
        self.addCleanup(dialog.deleteLater)
        return dialog, draft

    def test_reject_and_adjust_proposal_without_mutating_draft(self):
        dialog, draft = self.dialog()
        before = draft.to_dict()
        dialog.decisions_table.item(1, 0).setCheckState(Qt.CheckState.Unchecked)
        dialog.decisions_table.cellWidget(0, 2).setValue(1.750)
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertEqual(dialog.review().accepted_ranges(), [(0, 1750)])
        self.assertIn("Reviewer adjusted", dialog.review().decisions[0].reason)
        dialog.reject()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(draft.to_dict(), before)

    def test_protection_blocks_approval_and_keep_full_source_recovers(self):
        source = source_fixture()
        source.protected_ranges = [[1500, 4500]]
        dialog, _ = self.dialog(source)
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertIn("protected", dialog.feedback.text())
        dialog.accept()
        self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
        dialog.keep_full_source()
        self.assertTrue(dialog.save_button.isEnabled())
        self.assertEqual(dialog.review().accepted_ranges(), [(0, 6000)])
        self.assertTrue(all(not item.accepted for item in dialog.review().decisions[:2]))
        dialog.accept()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_all_rejected_or_reversed_ranges_cannot_save(self):
        dialog, _ = self.dialog()
        for row in range(dialog.decisions_table.rowCount()):
            dialog.decisions_table.item(row, 0).setCheckState(Qt.CheckState.Unchecked)
        self.assertFalse(dialog.save_button.isEnabled())
        dialog.decisions_table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        dialog.decisions_table.cellWidget(0, 1).setValue(3)
        self.assertFalse(dialog.save_button.isEnabled())

    def test_protected_range_editor_supports_remove_and_cancel(self):
        source = source_fixture()
        dialog = ProtectedRangesDialog(source)
        self.addCleanup(dialog.deleteLater)
        dialog.ranges_table.add_range(123, 2345)
        self.assertEqual(dialog.ranges(), [[123, 2345]])
        self.assertTrue(dialog.ok_button.isEnabled())
        dialog.ranges_table.cellWidget(0, 0).setValue(3)
        self.assertFalse(dialog.ok_button.isEnabled())
        dialog.ranges_table.remove_selected()
        self.assertTrue(dialog.ok_button.isEnabled())
        dialog.reject()
        self.assertEqual(source.protected_ranges, [])


if __name__ == "__main__":
    unittest.main()
