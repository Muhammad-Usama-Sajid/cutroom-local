"""Unmarked Quran recitation is found and protected before an Auto Edit plans (recitation_guard; architecture audit,
17 Nov 2026, fix prompt Phase 2 item 5: Complete Edit did not detect recitation, so it could be cut like talk)."""

import unittest
import uuid

from PySide6.QtWidgets import QApplication

import auto_plan
import command_catalog
import recitation_guard
from project import Editor, Project, Source, plain_data

FATIHA = ("بسم الله الرحمن الرحيم الحمد لله رب العالمين الرحمن الرحيم مالك يوم الدين إياك نعبد وإياك "
          "نستعين اهدنا الصراط المستقيم صراط الذين أنعمت عليهم غير المغضوب عليهم ولا الضالين")


def bayan(recited_at=10000):
    """A 40 s talk: English words, Al-Fatiha recited from ``recited_at`` (400 ms a word), then words again."""
    cues = [[at, at + 1800, "and this is what our teachers told us"] for at in range(0, recited_at - 1000, 2000)]
    words = FATIHA.split()
    cues += [[recited_at + index * 400, recited_at + index * 400 + 350, word] for index, word in enumerate(words)]
    after = recited_at + len(words) * 400 + 1000
    cues += [[at, at + 1800, "so remember this every day"] for at in range(after, 38000, 2000)]
    editor = Editor(Project.new("Bayan"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    source = Source(uuid.uuid4().hex, "bayan.mp4", "bayan.mp4", "Video", 40000, True, True, 1920, 1080, 30.0,
                    transcript=cues)
    source_id = editor.add_source(source)
    editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=40000)
    return editor, source_id, (recited_at, recited_at + len(words) * 400)


class RecitationGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()

    def test_the_recitation_is_found_and_protected_on_the_planning_copy(self):
        editor, source_id, (start, end) = bayan()
        steps = recitation_guard.protect_steps(editor.project, "clean_talk")
        self.assertEqual([step.cmd for step in steps], ["media.protect_ranges"])
        (first, last), = steps[0].args["ranges"]
        self.assertLessEqual(first, start + 400)
        self.assertGreaterEqual(last, end - 400)
        self.assertIn("1:", steps[0].reason)  # The reference (Al-Fatiha) in plain words.
        base = auto_plan.plan_base(editor.project, "clean_talk")
        self.assertEqual(base.source(source_id).protected_ranges, steps[0].args["ranges"])
        self.assertEqual(editor.project.source(source_id).protected_ranges, [], "the open project is not touched")
        self.assertEqual(recitation_guard.protect_steps(base, "clean_talk"), [], "already protected: nothing new")

    def test_a_plan_that_cuts_inside_the_recitation_is_refused_and_a_good_one_marks_it_in_one_undo(self):
        editor, source_id, (start, _end) = bayan()
        before = plain_data(editor.project)
        cut = auto_plan.Plan("clean_talk", "", [auto_plan.Step("timeline.extract_many",
                                                               {"ranges": [[start + 1200, start + 2400]]})])
        with self.assertRaisesRegex(ValueError, "never cut"):
            auto_plan.apply_plan(editor, cut, [0])
        self.assertEqual(plain_data(editor.project), before, "refused: nothing changed")
        marker = auto_plan.Plan("clean_talk", "", [auto_plan.Step("marker.add", {"position_ms": 1000, "name": "x"})])
        auto_plan.apply_plan(editor, marker, [0])
        self.assertTrue(editor.project.source(source_id).protected_ranges, "marked on the project")
        editor.undo()
        self.assertEqual(plain_data(editor.project), before, "one undo takes the mark and the plan back")

    def test_a_video_set_to_not_islamic_is_not_searched_and_talk_alone_finds_nothing(self):
        editor, _source_id, _range = bayan()
        editor.project.islamic_video = "off"
        self.assertEqual(recitation_guard.protect_steps(editor.project, "clean_talk"), [])
        plain = Editor(Project.new("Talk"))
        talk = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 20000, True, True, 1920, 1080, 30.0,
                      transcript=[[at, at + 1800, "a calm talk about patience"] for at in range(0, 18000, 2000)])
        plain.add_clip(plain.add_source(talk), "v1", start_ms=0, in_ms=0, duration_ms=20000)
        self.assertEqual(recitation_guard.protect_steps(plain.project, "clean_talk"), [])
        self.assertIs(auto_plan.plan_base(plain.project, "clean_talk"), plain.project)


if __name__ == "__main__":
    unittest.main()
