"""Motion personalities (plan v2 B6, section 6.5 row 12): easing.MOTION_PERSONALITIES are named ways of moving
(Calm, Energetic, Documentary, Playful, Premium, Corporate) built on the motion presets; Editor.apply_motion_personality
(keyframe.motion_personality) puts one on titles' and graphics' keyframes in one undo: entrance and exit curves,
the tempo, the stagger between clips, and a fade in / out for a clip with no animation."""

import unittest

import command_catalog
import command_layer
from effects import Graphic
import easing
from project import Editor, Project


def project_with_titles(count=2, duration=4000):
    command_catalog.install_commands()
    editor = Editor(Project.new("Titles"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    tracks = ["v2"] + [editor.add_track("Video") for _index in range(count - 1)]
    ids = [editor.add_graphic(Graphic(kind="text", text=f"Title {index}"), tracks[index], 0, duration,
                              name=f"Title {index}") for index in range(count)]
    return Editor(editor.project), ids


class TableTests(unittest.TestCase):
    def test_every_personality_has_valid_curves_tempo_and_words(self):
        self.assertEqual(set(easing.MOTION_PERSONALITIES),
                         {"Calm", "Energetic", "Documentary", "Playful", "Premium", "Corporate"})
        for name, style in easing.MOTION_PERSONALITIES.items():
            easing.validate_curve(style["enter"])
            easing.validate_curve(style["exit"])
            self.assertGreater(style["tempo"], 0, name)
            self.assertGreaterEqual(style["stagger_ms"], 0, name)
            self.assertTrue(style["words"], name)
        self.assertEqual(easing.personality("energetic")["enter"], easing.MOTION_PRESETS["Enter"]["curve"])
        self.assertTrue(easing.overshoots(easing.personality("Playful")["enter"]))
        self.assertFalse(easing.overshoots(easing.personality("Calm")["enter"]))
        with self.assertRaises(ValueError):
            easing.personality("Sleepy")


class ApplyTests(unittest.TestCase):
    def test_a_clip_without_animation_gets_a_fade_in_and_out_in_the_personality(self):
        editor, (title, _other) = project_with_titles()
        before = editor.history()[1]
        result = editor.apply_motion_personality([title], "Calm")
        self.assertEqual(result, {"personality": "Calm", "clips": 1, "keys": 4})
        self.assertEqual(editor.history()[1], before + 1, "One undo")
        effect = next(e for e in editor.project.clip(title).effects if e.kind == "transform")
        keys = effect.keyframes["opacity"]
        calm = easing.MOTION_PERSONALITIES["Calm"]
        self.assertEqual([key.time_ms for key in keys], [0, 630, 4000 - 490, 4000])   # 450 / 350 ms x 1.4.
        self.assertEqual([key.value for key in keys], [0.0, 1.0, 1.0, 0.0])
        self.assertEqual(keys[0].curve, calm["enter"])
        self.assertEqual(keys[2].curve, calm["exit"])
        self.assertEqual(keys[0].interpolation, "cubic")
        editor.undo()
        self.assertEqual(editor.project.clip(title).effects, [])
        short, (only,) = project_with_titles(1, duration=1000)
        short.apply_motion_personality([only], "Energetic")
        keys = short.project.clip(only).effects[0].keyframes["opacity"]
        self.assertEqual([key.time_ms for key in keys], [0, 315], "Too short for a fade out")
        none, (plain,) = project_with_titles(1)
        self.assertEqual(none.apply_motion_personality([plain], "Calm", add_missing=False)["keys"], 0)

    def test_existing_keys_are_retimed_by_the_tempo_and_eased(self):
        editor, (title, _other) = project_with_titles(duration=6000)
        effect_id = editor.add_effect(title, "transform")
        for time_ms, value in ((0, 0.0), (500, 1.0), (5000, 1.0), (6000, 0.0)):
            editor.set_keyframe(title, effect_id, "opacity", time_ms, value)
        editor.set_keyframe(title, effect_id, "scale", 200, 0.5)
        editor.set_keyframe(title, effect_id, "scale", 600, 1.0)
        editor.apply_motion_personality([title], "Energetic")
        effect = editor.project.clip(title).effects[0]
        opacity = effect.keyframes["opacity"]
        # Entrance keys spread by 0.7 from the first key; exit keys back from the last key.
        self.assertEqual([key.time_ms for key in opacity], [0, 350, 5300, 6000])
        self.assertEqual(opacity[0].curve, easing.MOTION_PRESETS["Enter"]["curve"])
        self.assertEqual(opacity[1].curve, easing.MOTION_PRESETS["Enter"]["curve"], "The hold between is eased in")
        self.assertEqual(opacity[2].curve, easing.MOTION_PRESETS["Exit"]["curve"])
        scale = effect.keyframes["scale"]
        self.assertEqual([key.time_ms for key in scale], [200, 480])

    def test_several_clips_enter_one_after_another(self):
        editor, (first, second) = project_with_titles()
        editor.apply_motion_personality([first, second], "Documentary")
        starts = [editor.project.clip(ident).effects[0].keyframes["opacity"][0].time_ms for ident in (first, second)]
        self.assertEqual(starts, [0, easing.MOTION_PERSONALITIES["Documentary"]["stagger_ms"]])
        ends = [editor.project.clip(ident).effects[0].keyframes["opacity"][-1].time_ms for ident in (first, second)]
        self.assertEqual(ends, [4000, 4000], "Exits are not staggered past the clip's end")

    def test_bad_requests_are_refused_without_a_change(self):
        editor, (title, _other) = project_with_titles()
        before = editor.history()[1]
        for args in (([], "Calm"), ([title, title], "Calm"), ([title], "Sleepy")):
            with self.assertRaises(ValueError):
                editor.apply_motion_personality(*args)
        self.assertEqual(editor.history()[1], before)

    def test_the_command_is_registered_with_its_choices(self):
        command_catalog.install_commands()
        spec = command_layer.get("keyframe.motion_personality")
        self.assertEqual(spec.method, "apply_motion_personality")
        entry = next(item for item in command_catalog.ENTRIES if item["id"] == "keyframe.motion_personality")
        self.assertEqual(set(entry["ranges"]["personality"]["choices"]), set(easing.MOTION_PERSONALITIES))


if __name__ == "__main__":
    unittest.main()
