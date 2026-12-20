"""The critic's gate as a regression test (docs/PHASE_B_VISION.md section 4; order of work step 14): the ten golden
tasks hold 50 seeded defects, at least five of each kind of section 3; one task of each family (a talk with a face
and a documentary) goes through Vidu's agent runtime with a planner that proposes nothing, and every seeded defect
is found by the critic and gone after Cutroom's own fixes - by the same checks and by the gate's own independent
check - within the run's budget; and with Cutroom's fixes switched off nothing counts as fixed (the gate is not
vacuous). The whole gate runs in the Self-Test's Full mode and as `python benchmarks/critic_gate.py`."""

from collections import Counter
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
import critic_gate  # noqa: E402


def _ready() -> bool:
    """FFmpeg, OpenCV and the test media the golden tasks are built from."""
    try:
        from media_engine import discover_tools
        discover_tools()
        import tracking
    except Exception:  # noqa: BLE001 - no FFmpeg: skipped with the reason below
        return False
    return (tracking.available() and (critic_gate.TEST_MEDIA / "photos" / "portrait.jpg").is_file()
            and (critic_gate.TEST_MEDIA / "sample_video.mp4").is_file())


@unittest.skipUnless(_ready(), "Needs FFmpeg, OpenCV and test_media/photos/portrait.jpg and sample_video.mp4")
class CriticGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media = critic_gate.make_media()

    def test_ten_golden_tasks_hold_fifty_seeded_defects_of_every_kind(self):
        tasks = [build(self.media) for build in critic_gate.TASKS.values()]
        kinds = Counter(defect["kind"] for task in tasks for defect in task.defects)
        self.assertEqual((len(tasks), sum(kinds.values())), (10, 50))
        self.assertEqual(set(kinds), set(critic_gate.KINDS))
        self.assertTrue(all(count >= 5 for count in kinds.values()), kinds)
        self.assertEqual({task.family for task in tasks}, {"talk", "documentary"})
        self.assertTrue(any(task.project.height > task.project.width for task in tasks), "Shorts are among them")

    def test_one_task_of_each_family_passes_the_gate(self):
        result = critic_gate.run_gate(["talk-en-a", "doc-a"], progress=lambda _line: None)
        kinds = set()
        for run in result["runs"]:
            self.assertEqual(run["over_budget"], [], run["task"])
            self.assertEqual(run["outcome"], "ready")
            self.assertLessEqual(run["own_rounds"], run["limits"]["own_rounds"])
            for defect in run["defects"]:
                kinds.add(defect["kind"])
                with self.subTest(task=run["task"], kind=defect["kind"], clip=defect["clip"]):
                    self.assertTrue(defect["seeded"], "The gate's own check sees the seeded defect")
                    self.assertTrue(defect["found"], "The critic finds it")
                    self.assertTrue(defect["gone_by_checks"], "The same checks no longer find it after the fixes")
                    self.assertTrue(defect["gone_by_gate"], "The gate's independent check agrees")
        self.assertEqual(kinds, set(critic_gate.KINDS) - {"safe_zones"}, "Every kind but the Shorts' own")
        summary = result["summary"]
        self.assertEqual((summary["defects"], summary["found"], summary["fixed"]), (10, 10, 10))
        self.assertTrue(summary["gate"]["passed"])

    def test_without_cutroms_fixes_nothing_counts_as_fixed(self):
        with mock.patch("rules_engine.fixes", return_value=[]):
            result = critic_gate.run_gate(["doc-a"], progress=lambda _line: None)
        summary = result["summary"]
        self.assertEqual((summary["found"], summary["fixed"]), (5, 0))
        self.assertFalse(summary["gate"]["passed"])


if __name__ == "__main__":
    unittest.main()
