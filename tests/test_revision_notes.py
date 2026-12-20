"""Plan v2 B5, section 6.4 row 4: timestamped revision notes.

In the review dialog the owner writes notes tied to a time ("at 0:42 the cut is too early"); Revise Plan sends them
with the words, the feedback history keeps them for the next rounds (agent_runtime.FeedbackHistory), every revision
of the plan is kept so A/B compares two of them (ab_compare.RevisionStore), and the review list shows a step's beat.
"""

import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import ab_compare
from ab_compare import ABCompareDialog, ChoiceStore, RevisionStore, load_pairs, plan_text, show_revisions
from agent_runtime import FeedbackHistory
from auto_edit_ui import PlanReviewDialog, notes_text, parse_time, time_text
from auto_plan import Plan, Step


def a_plan(summary="Tighten", reason="a pause", beat=""):
    return Plan("clean_talk", summary, [Step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, reason, 0.9,
                                             beat=beat),
                                        Step("marker.add", {"position_ms": 500, "name": "Hook"}, "the opening", 0.6)])


class TimeTextTests(unittest.TestCase):
    def test_typed_times(self):
        self.assertEqual(parse_time("0:42"), 42_000)
        self.assertEqual(parse_time("1:02.5"), 62_500)
        self.assertEqual(parse_time("1:02:03"), 3_723_000)
        self.assertEqual(parse_time(" 42,5 "), 42_500)
        for bad in ("", "abc", "1:2:3:4", "-3", "0:-1"):
            with self.assertRaises(ValueError):
                parse_time(bad)
        self.assertEqual(time_text(42_000), "0:42.0")
        self.assertEqual(notes_text([(42_000, "the cut is too early."), (5000, "  ")]),
                         "At 0:42.0: the cut is too early.")


class ReviewDialogNotesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_notes_at_a_time_go_with_revise_plan(self):
        dialog = PlanReviewDialog(a_plan(), mode="keep", playhead=lambda: 61_500)
        try:
            sent = []
            dialog.reviseRequested.connect(sent.append)
            dialog.note_time.setText("0:4x")
            dialog.note_text.setText("the cut is too early")
            dialog.add_note_button.click()
            self.assertIn("is not a time", dialog.notes_feedback.text())
            self.assertEqual(dialog.revision_notes(), [])
            dialog.note_time.setText("0:42")
            dialog.add_note_button.click()
            dialog.playhead_button.click()
            self.assertEqual(dialog.note_time.text(), "1:01.5", "At Playhead fills the time")
            dialog.note_text.setText("keep this laugh")
            dialog.add_note_button.click()
            self.assertEqual(dialog.revision_notes(), [(42_000, "the cut is too early"), (61_500, "keep this laugh")])
            self.assertEqual(dialog.notes_list.item(0).text(), "At 0:42.0: the cut is too early")
            dialog.notes_list.setCurrentRow(1)
            dialog.remove_note_button.click()
            dialog.revision.setText("keep the first minute")
            dialog.revise_button.click()
            self.assertEqual(sent, ["keep the first minute\nNotes at these times of the sequence:\n"
                                    "At 0:42.0: the cut is too early."])
            asked = []
            dialog.compareRequested.connect(lambda: asked.append(True))
            dialog.compare_button.click()
            self.assertEqual(asked, [True])
        finally:
            dialog.deleteLater()

    def test_notes_alone_revise_and_the_after_view_hides_them(self):
        dialog = PlanReviewDialog(a_plan(), mode="keep")
        try:
            self.assertFalse(dialog.playhead_button.isVisibleTo(dialog), "No playhead given: no At Playhead")
            sent = []
            dialog.reviseRequested.connect(sent.append)
            dialog.add_note(3000, "too fast")
            dialog.revise_button.click()
            self.assertEqual(sent, ["Notes at these times of the sequence:\nAt 0:03.0: too fast."])
        finally:
            dialog.deleteLater()
        after = PlanReviewDialog(a_plan(), mode="after")
        try:
            self.assertFalse(after.notes_group.isVisibleTo(after))
            self.assertFalse(after.compare_button.isVisibleTo(after))
        finally:
            after.deleteLater()

    def test_the_beat_column(self):
        dialog = PlanReviewDialog(a_plan(beat="hook"), mode="keep")
        try:
            self.assertEqual(dialog.tree.headerItem().text(3), "Beat")
            beats = []
            for row in range(dialog.tree.topLevelItemCount()):
                item = dialog.tree.topLevelItem(row)
                beats.append(item.text(3))
                for child in range(item.childCount()):
                    beats.append(item.child(child).text(3))
            self.assertIn("Hook", beats)
            self.assertIn("", beats, "A step without a beat shows none")
        finally:
            dialog.deleteLater()


class FeedbackHistoryTests(unittest.TestCase):
    def test_notes_are_kept_per_project_and_read_by_the_next_round(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-feedback-") as folder:
            history = FeedbackHistory(folder)
            self.assertEqual(history.prompt_text("p1"), "")
            history.add("p1", "clean_talk", [(42_000, "the cut is  too early"), {"at_ms": 5000, "text": "slower"}],
                        words="keep the first minute", sequence="Sequence 1", revision=7)
            history.add("p2", "clean_talk", [(1000, "another video")])
            history.add("p1", "clean_talk", [], words="")  # Nothing to keep: nothing written.
            history.add("p1", "make_short", [], words="vertical please")
            entries = history.entries("p1")
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0]["notes"], [{"at_ms": 42_000, "text": "the cut is too early"},
                                                   {"at_ms": 5000, "text": "slower"}])
            self.assertEqual((entries[0]["sequence"], entries[0]["revision"]), ("Sequence 1", 7))
            text = history.prompt_text("p1", "clean_talk")
            self.assertIn("- At 0:42.0: the cut is too early", text)
            self.assertIn("- At 0:05.0: slower", text)
            self.assertNotIn("another video", text, "Another project's notes stay apart")
            self.assertNotIn("vertical", text, "Another goal's words stay apart")
            self.assertIn("- vertical please", history.prompt_text("p1", "make_short"))
            again = FeedbackHistory(folder)  # Read back from disk.
            self.assertEqual(len(again.entries()), 3)
            history.path.write_text(history.path.read_text(encoding="utf-8") + "not json\n", encoding="utf-8")
            self.assertEqual(len(history.entries()), 3, "A damaged line is skipped")


class RevisionStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_revisions_become_blind_pairs_that_keep_the_choice(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-revisions-") as folder:
            still = Path(folder) / "still.jpg"
            picture = QImage(64, 36, QImage.Format.Format_RGB888)
            picture.fill(0x336699)
            self.assertTrue(picture.save(str(still), "JPG"))
            store = RevisionStore(Path(folder) / "data")
            self.assertEqual(store.revisions("p/1"), [])
            store.keep("p/1", a_plan("First"), still=still)
            store.keep("p/1", a_plan("Second", "a shorter pause"), words="tighter", notes=[(42_000, "too early")],
                       findings=["face_cut"])
            store.keep("p/1", a_plan("Third"), words="looser")
            records = store.revisions("p/1")
            self.assertEqual([r["number"] for r in records], [1, 2, 3])
            self.assertEqual(records[0]["still"], "revision-1.jpg")
            self.assertEqual(records[1]["notes"], [{"at_ms": 42_000, "text": "too early"}])
            self.assertIn("1. timeline.extract", (Path(records[1]["folder"]) / "revision-2.txt").read_text("utf-8"))
            pairs = load_pairs(store.pairs_folder("p/1"))
            self.assertEqual(len(pairs), 2)
            first = next(pair for pair in pairs if pair["id"].endswith("-r1-r2"))
            self.assertEqual(first["kind"], "revision")
            self.assertEqual(sorted(first["order"].values()), ["revision 1", "revision 2"])
            self.assertEqual(first["favoured"], "revision 2", "The later revision is the favoured side")
            self.assertIn("too early", first["about"])
            self.assertEqual(sorted(pair["favoured_side"] for pair in pairs), ["A", "B"],
                             "The side the later revision takes changes from pair to pair (blind)")
            for pair in pairs:
                self.assertEqual(pair["order"][pair["favoured_side"]], pair["favoured"])
            with_still = first["order"]["A"] == "revision 1" and "A" or "B"
            self.assertTrue((Path(first["folder"]) / f"{with_still}.jpg").is_file())
            choices = ChoiceStore(Path(folder) / "data")
            later = "A" if first["order"]["A"] == "revision 2" else "B"
            self.assertTrue(choices.choose(first, later)["favoured"])
            pairs = load_pairs(store.pairs_folder("p/1"))  # Written again: the choice stays.
            first = next(pair for pair in pairs if pair["id"].endswith("-r1-r2"))
            self.assertIsNotNone(choices.choice(first))
            dialog = ABCompareDialog(Path(folder) / "data", store.pairs_folder("p/1"))
            try:
                labels = [dialog.list.item(row).text() for row in range(dialog.list.count())]
                self.assertTrue(any("revision 1 / revision 2" in label for label in labels), labels)
            finally:
                dialog.deleteLater()
            self.assertIn("Tighten", plan_text({"summary": "Tighten", "steps": []}))

    def test_show_revisions_needs_two(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-revisions-") as folder:
            messages = []
            window = SimpleNamespace(data_dir=Path(folder), statusBar=lambda: SimpleNamespace(
                showMessage=messages.append))
            self.assertIsNone(show_revisions(window, "p1"))
            self.assertIn("Revise the plan at least once", messages[0])
            RevisionStore(folder).keep("p1", a_plan("One"))
            RevisionStore(folder).keep("p1", a_plan("Two"))
            with mock.patch.object(ab_compare, "show_ab_compare", return_value="dialog") as shown:
                self.assertEqual(show_revisions(window, "p1"), "dialog")
            self.assertEqual(Path(shown.call_args[0][1]).name, "pairs")


class ControllerWiringTests(unittest.TestCase):
    """The Auto Edit controller keeps each revision with the notes that asked for it, and the next plan's prompt
    reads the notes of earlier rounds."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_keep_revision_and_feedback_text(self):
        from auto_edit_window import AutoEditController
        with tempfile.TemporaryDirectory(prefix="cutroom-wiring-") as folder:
            window = SimpleNamespace(data_dir=Path(folder), editor=SimpleNamespace(
                project=SimpleNamespace(id="p1", sequence_name="Sequence 1"), revision=3))
            controller = SimpleNamespace(window=window)
            controller.feedback_history = lambda: AutoEditController.feedback_history(controller)
            state = {"trace": SimpleNamespace(findings={"face_cut": 1})}
            AutoEditController._keep_revision(controller, a_plan("One"), state)
            AutoEditController._keep_revision(controller, a_plan("Two"), state, words="tighter",
                                              notes=[(42_000, "too early")])
            records = RevisionStore(folder).revisions("p1")
            self.assertEqual([r["summary"] for r in records], ["One", "Two"])
            self.assertEqual(records[1]["findings"], ["face_cut"])
            self.assertEqual(FeedbackHistory(folder).entries("p1")[0]["revision"], 3)
            text = AutoEditController.feedback_text(controller, "clean_talk")
            self.assertIn("At 0:42.0: too early", text)
            self.assertEqual(AutoEditController.feedback_text(controller, "make_short"), "")
            data = json.loads((Path(folder) / "ai" / "feedback.jsonl").read_text("utf-8").splitlines()[0])
            self.assertEqual(data["words"], "tighter")


if __name__ == "__main__":
    unittest.main()
