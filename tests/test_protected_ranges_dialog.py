"""The protected-recitation editor (auto_edit_review.ProtectedRangesDialog), switched on by the owner's decision of
12 November 2026 (question 1, option A) while its hands-on checks stay pending.

The dialog says the check is pending, keeps the hand-marked ranges, and "Add Detected Recitation" adds the Arabic
recitation the transcript shows, joined with what is already marked (an overlapping range is extended, never
doubled). Without a transcript, or without Arabic words, it says what to do and changes nothing.
"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from auto_edit_review import PENDING_CHECK, ProtectedRangesDialog, detected_recitation, merge_ranges
from command_fixtures import basic

RECITATION = [[2000, 2400, "بِسْمِ"], [2450, 2900, "اللَّهِ"], [2950, 3500, "الرَّحْمَٰنِ"], [3550, 4100, "الرَّحِيمِ"]]
TALK = [[500, 900, "Today"], [950, 1400, "we"], [1450, 1900, "begin."]] + RECITATION + \
       [[6000, 6400, "And"], [6450, 6900, "then."]]


class ProtectedRangesDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def source(self, words, protected=()):
        editor, refs = basic()
        if words:
            editor.set_source_transcript(refs["talk"], [[words[0][0], words[-1][1], "talk"]], words)
        if protected:
            editor.set_source_protected_ranges(refs["talk"], [list(item) for item in protected])
        return editor.project.source(refs["talk"])

    def dialog(self, source):
        dialog = ProtectedRangesDialog(source)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_merge_joins_overlapping_and_touching_ranges(self):
        self.assertEqual(merge_ranges([[5000, 6000], [1000, 2000], [1500, 2500], [2500, 3000]]),
                         [[1000, 3000], [5000, 6000]])

    def test_the_dialog_says_the_hands_on_check_is_pending_and_keeps_marked_ranges(self):
        dialog = self.dialog(self.source(TALK, protected=[[8000, 9000]]))
        self.assertEqual(dialog.pending_note.text(), PENDING_CHECK)
        self.assertEqual(dialog.ranges(), [[8000, 9000]])
        self.assertTrue(dialog.ok_button.isEnabled())

    def test_detected_recitation_is_added_and_joined_with_marked_ranges(self):
        source = self.source(TALK, protected=[[3800, 4600]])  # Marked by hand, overlapping the recitation's end.
        self.assertEqual(detected_recitation(source), [[2000, 4100]], "The hand-marked range is not 'detected'")
        dialog = self.dialog(source)
        self.assertEqual(dialog.add_detected(), 1)
        self.assertEqual(dialog.ranges(), [[2000, 4600]], "Extended, not doubled")
        self.assertIn("Added the detected recitation", dialog.feedback.text())
        self.assertEqual(dialog.add_detected(), 0, "Pressing again changes nothing")
        self.assertIn("already protected", dialog.feedback.text())
        self.assertTrue(dialog.ok_button.isEnabled())

    def test_a_sound_only_recording_can_be_protected_and_a_picture_cannot(self):
        """A Bayan is often a sound file: protection is for any recording with sound (it was video only)."""
        editor, refs = basic()
        editor.set_source_protected_ranges(refs["music"], [[1000, 5000]])
        self.assertEqual(editor.project.source(refs["music"]).protected_ranges, [[1000, 5000]])
        with self.assertRaisesRegex(ValueError, "recording with sound"):
            editor.set_source_protected_ranges(refs["photo"], [[0, 1000]])
        editor.undo()
        self.assertEqual(editor.project.source(refs["music"]).protected_ranges, [])

    def test_without_a_transcript_or_arabic_words_nothing_changes(self):
        dialog = self.dialog(self.source([]))
        self.assertEqual(dialog.add_detected(), 0)
        self.assertIn("Transcribe it first", dialog.feedback.text())
        self.assertEqual(dialog.ranges(), [])
        english = self.dialog(self.source([[500, 900, "Only"], [950, 1400, "English."]]))
        self.assertEqual(english.add_detected(), 0)
        self.assertIn("No Arabic recitation", english.feedback.text())


if __name__ == "__main__":
    unittest.main()
