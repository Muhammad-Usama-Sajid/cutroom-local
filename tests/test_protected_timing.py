"""A protected part of a recording (recitation, Arabic quotations) keeps its timing: Clip Speed, the rate conform, a
speed ramp and Reverse are refused on a clip that shows part of a protected range (the owner's rule in
docs/DECISIONS.md; found missing by the Recitation sound profile helper on 13 November 2026). Clips outside the
protected range, and speed back to 100 %, still work."""

import tempfile
import unittest

from command_fixtures import basic
from project import refuse_protected_timing
import reverse_media
import speed_curve
import time_stretch  # noqa: F401 - attaches Editor.conform_clip_rate


class ProtectedTimingTests(unittest.TestCase):
    def setUp(self):
        self.editor, self.refs = basic()
        project = self.editor.project
        self.clip = project.clip(self.refs["v1a"])  # Shows talk.mp4 0-10 s.
        self.other = project.clip(self.refs["v1b"])  # Shows talk.mp4 20-30 s.
        self.editor.set_source_protected_ranges(self.clip.source_id, [[4000, 6000]])  # A verse at 4-6 s.

    def test_clip_speed_is_refused_on_a_protected_part_and_allowed_elsewhere(self):
        before = self.editor.project.to_dict()
        with self.assertRaisesRegex(ValueError, "protected part of talk.mp4 \\(4 to 6 s"):
            self.editor.set_clip_speed(self.clip.id, 1.5)
        self.assertEqual(self.editor.project.to_dict(), before, "Nothing changed")
        self.editor.set_clip_speed(self.other.id, 1.5)
        self.assertEqual(self.editor.project.clip(self.other.id).speed, 1.5)

    def test_the_rate_conform_ramp_and_reverse_are_refused_too(self):
        self.editor.set_sequence_settings(width=1920, height=1080, fps=24)  # The 30 fps talk would need a conform.
        clip = self.editor.project.clip(self.clip.id)
        with self.assertRaisesRegex(ValueError, "Conforming the rate would change the timing"):
            self.editor.conform_clip_rate(clip.id)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "A speed ramp would change the timing"):
                speed_curve.speed_curve_media(self.editor.project, clip.id, folder, start_speed=1.0, end_speed=2.0)
            with self.assertRaisesRegex(ValueError, "Reversing would change the timing"):
                reverse_media.reverse_clip_media(self.editor.project, clip.id, folder)

    def test_a_clip_whose_span_misses_the_protected_range_passes_the_guard(self):
        refuse_protected_timing(self.editor.project, self.other, "Changing the speed")  # 20-30 s: no overlap.
        self.editor.set_source_protected_ranges(self.clip.source_id, [])
        refuse_protected_timing(self.editor.project, self.clip, "Changing the speed")


if __name__ == "__main__":
    unittest.main()
