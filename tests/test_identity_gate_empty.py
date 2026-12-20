"""A keyed Transform that never moves on a clip piece must not write an empty FFmpeg enable='' (live playback broke
on 16 Nov 2026: "perspective: Error when evaluating the expression '' for enable"; architecture audit F3)."""

import unittest

import fast_effects
from effects import EFFECT_SPECS, Graphic
from project import Editor, Project


class EmptyGateTests(unittest.TestCase):
    def still_punch_in(self):
        """A punch-in whose keys all hold scale 1 on this piece: every frame is the identity map."""
        editor = Editor(Project.new("Still punch-in"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        clip = editor.add_graphic(Graphic(kind="rectangle", text="", x=20, y=20, width=100, height=40,
                                          color="#3366cc"), "v1", 0, 2000)
        effect = editor.add_effect(clip, "transform")
        editor.set_keyframe(clip, effect, "scale", 0, 1.0, "linear")
        editor.set_keyframe(clip, effect, "scale", 1000, 1.0, "linear")
        project = editor.project
        effect = project.clip(clip).effects[0] if isinstance(clip, str) else clip.effects[0]
        return project, effect

    def test_no_moving_frame_switches_the_warp_off_instead_of_an_empty_enable(self):
        project, effect = self.still_punch_in()
        values = {**EFFECT_SPECS["transform"]["defaults"], **effect.params}
        later = 1200  # The clip piece after a cut starts past the keys (a frame on a key's time counts as moving).
        self.assertEqual(fast_effects.moving_frames(effect, values, later, project, 20), [],
                         "every frame of this piece is the identity map")
        filters = "".join(fast_effects.animated_geometry_filters(effect, values, later, project, 320, 180, "g",
                                                                 frame_count=20))
        self.assertNotIn("enable=''", filters)
        self.assertIn("enable='0'", filters)


if __name__ == "__main__":
    unittest.main()
