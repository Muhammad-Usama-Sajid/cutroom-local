"""Overshoot easing, the named motion presets, the spring and stagger generators (plan v2 B6, section 6.5 rows 3-4).

Checked: a curve's Y handles may leave 0..1 (the value passes its target and comes back) while the X handles may
not; the Back Out curve overshoots through progress(), effect_value() and FFmpeg's expression alike; the four motion
presets (Enter, Exit, Move, Back-out) give two keys with their curve and length; the frame grid of a 29.97
sequence is exact (frame n at round(n * 1001 / 30) ms); a spring's keys sit on that grid, start and end exactly,
overshoot when under-damped and never when critically damped; the stagger orders; and the four commands
(keyframe.motion_preset, keyframe.spring, keyframe.stagger, effect.draw_on) on the fixture with undo, in the catalog
and in the menu catalog; a transition template may carry an overshoot curve."""

from fractions import Fraction
import math
import shutil
import subprocess
import unittest

import command_catalog
import command_fixtures
import command_layer
import easing
from easing import (MOTION_PRESETS, OVERSHOOT_PRESETS, PRESETS, frame_times, preset_keys, progress, spring_keys,
                    spring_position, stagger_offsets, validate_curve)
from effects import Keyframe, effect_value, keyframes_from_preset, new_effect
import media_engine as engine
import motion_templates
from project import plain_data
from ui_command_catalog import UI_COMMANDS


class OvershootCurveTests(unittest.TestCase):
    def test_y_handles_may_leave_the_square_but_x_handles_may_not(self):
        for curve in OVERSHOOT_PRESETS.values():
            validate_curve(curve)
            self.assertTrue(easing.overshoots(curve))
        for curve in PRESETS.values():
            self.assertFalse(easing.overshoots(curve))
        for bad in ([-0.1, 0, 1, 1], [0, 0, 1.2, 1], [0, -5, 1, 1], [0, 0, 1, 6], [0, 0, 1], [0, float("nan"), 1, 1]):
            with self.assertRaises(ValueError):
                validate_curve(bad)

    def test_back_out_passes_its_target_and_comes_back(self):
        curve = OVERSHOOT_PRESETS["Back Out"]
        values = [progress(step / 100, curve) for step in range(101)]
        self.assertGreater(max(values), 1.05, "The value goes past 1")
        self.assertEqual((values[0], values[-1]), (0.0, 1.0), "and ends exactly at 1")
        peak = values.index(max(values))
        self.assertTrue(all(values[i] <= values[i + 1] + 1e-9 for i in range(peak)), "Up to the peak")
        self.assertTrue(all(values[i] >= values[i + 1] - 1e-9 for i in range(peak, 100)), "then back down")
        back_in = [progress(step / 100, OVERSHOOT_PRESETS["Back In"]) for step in range(101)]
        self.assertLess(min(back_in), -0.02, "Back In pulls back below 0 first")

    def test_effect_value_overshoots_with_a_cubic_back_out_key(self):
        effect = new_effect("transform")
        effect.keyframes["scale"] = [Keyframe(0, 1.0, "cubic", list(OVERSHOOT_PRESETS["Back Out"])), Keyframe(1000, 2.0)]
        sampled = [effect_value(effect, "scale", t) for t in range(0, 1001, 50)]
        self.assertGreater(max(sampled), 2.05)
        self.assertEqual(sampled[-1], 2.0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_ffmpeg_evaluates_the_overshoot_curve_like_python(self):
        effect = new_effect("transform")
        effect.keyframes["opacity"] = [Keyframe(0, 0.0, "cubic", list(OVERSHOOT_PRESETS["Back Out"])), Keyframe(1000, 1.0)]
        expression = engine._animated_expression(effect, "opacity")
        # 200 * the value: an overshoot to 1.1 reads 220, so the clip at 255 never hides it.
        graph = f"color=c=white:s=16x16:r=10:d=1,format=gbrap,geq=r='200*({expression})':g=0:b=0:a=255"
        result = subprocess.run([engine.discover_tools()[0], "-v", "error", "-f", "lavfi", "-i", graph,
                                 "-pix_fmt", "rgba", "-frames:v", "10", "-f", "rawvideo", "pipe:1"],
                                capture_output=True, check=True, timeout=30, **engine._process_options())
        size = 16 * 16 * 4
        reds = [result.stdout[index * size] for index in range(10)]
        for index, red in enumerate(reds):
            self.assertAlmostEqual(red, 200 * effect_value(effect, "opacity", index * 100), delta=1.5, msg=f"frame {index}")
        self.assertGreater(max(reds), 205, "FFmpeg shows the overshoot too")


class MotionPresetTests(unittest.TestCase):
    def test_the_four_presets_give_two_keys_with_their_curve_and_length(self):
        self.assertEqual(list(MOTION_PRESETS), ["Enter", "Exit", "Move", "Back-out"])
        for name, item in MOTION_PRESETS.items():
            keys = preset_keys(name, 0.0, 1.0, 2000)
            self.assertEqual([key[0] for key in keys], [2000, 2000 + item["duration_ms"]], name)
            self.assertEqual((keys[0][1], keys[1][1], keys[0][2], keys[0][3]), (0.0, 1.0, "cubic", item["curve"]))
            self.assertTrue(item["words"] and "(" in item["words"], "Each preset says in plain words what it does")
        self.assertTrue(easing.overshoots(easing.preset_curve("Enter")), "Enter lands with an overshoot")
        self.assertTrue(easing.overshoots(easing.preset_curve("Exit")), "Exit pulls back first")
        self.assertFalse(easing.overshoots(easing.preset_curve("Move")))
        self.assertEqual(preset_keys("Ease Out", 1.0, 0.0, 0, 300)[1][0], 300, "Plain presets need a duration")
        with self.assertRaisesRegex(ValueError, "duration"):
            preset_keys("Ease Out", 1.0, 0.0, 0)
        with self.assertRaisesRegex(ValueError, "Unknown easing preset"):
            preset_keys("Swoosh", 0.0, 1.0, 0)
        keyframes = keyframes_from_preset("Back-out", 0.5, 1.0, 100)
        self.assertEqual([type(key) for key in keyframes], [Keyframe, Keyframe])
        self.assertEqual(keyframes[0].curve, OVERSHOOT_PRESETS["Back Out"])

    def test_a_transition_template_may_carry_an_overshoot_curve(self):
        payload = motion_templates.preset_transition("Enter")
        self.assertEqual((payload["style"], payload["duration_ms"], payload["curve"]),
                         ("fade_in", 450, MOTION_PRESETS["Enter"]["curve"]))
        motion_templates.validate("transition", payload)
        self.assertEqual(motion_templates.preset_transition("Exit", 200)["style"], "fade_out")
        self.assertEqual(motion_templates.preset_transition("Move")["style"], "dissolve")
        with self.assertRaises(ValueError):
            motion_templates.preset_transition("Linear")


class FrameGridAndSpringTests(unittest.TestCase):
    def test_the_29_97_frame_grid_is_exact(self):
        times = frame_times(0, 1000, "29.97")
        self.assertEqual(times[:10], [0, 33, 67, 100, 133, 167, 200, 234, 267, 300])
        self.assertEqual(times[-1], 1001, "Frame 30 of 29.97 sits at 1001 ms")
        self.assertEqual(len(times), 31)
        for index, time_ms in enumerate(times):
            self.assertEqual(time_ms, math.floor(Fraction(index * 1001, 30) + Fraction(1, 2)))
        self.assertEqual(frame_times(500, 100, 30)[:4], [500, 533, 567, 600])
        self.assertEqual(frame_times(0, 0, 25), [0])

    def test_spring_keys_sit_on_the_grid_start_and_end_exactly_and_overshoot_only_when_under_damped(self):
        keys = spring_keys(0.0, 1.0, start_ms=0, fps="29.97", stiffness=180.0, damping=10.0, mass=1.0)
        times = [time_ms for time_ms, _value in keys]
        self.assertEqual(times, frame_times(0, times[-1], "29.97"))
        self.assertEqual((keys[0][1], keys[-1][1]), (0.0, 1.0))
        self.assertGreater(max(value for _t, value in keys), 1.1, "A bouncy spring passes its target")
        for time_ms, value in keys[:-1]:   # The last key is pinned to the target itself.
            self.assertAlmostEqual(value, 1.0 + spring_position(time_ms / 1000, -1.0, stiffness=180.0, damping=10.0,
                                                                mass=1.0), places=5)
        self.assertLess(abs(spring_position(times[-1] / 1000, -1.0, stiffness=180.0, damping=10.0, mass=1.0)), 0.002,
                        "The spring had settled where the keys end")
        critical = 2 * math.sqrt(300.0 * 1.0)
        tight = spring_keys(0.0, 1.0, start_ms=0, fps=30, stiffness=300.0, damping=critical, mass=1.0)
        self.assertTrue(all(0.0 <= value <= 1.0 + 1e-9 for _t, value in tight), "Critically damped: no overshoot")
        self.assertLess(tight[-1][0], keys[-1][0], "and it settles sooner than the bouncy spring")
        slow = spring_keys(0.0, 1.0, start_ms=0, fps=30, stiffness=100.0, damping=40.0, mass=1.0)
        self.assertTrue(all(slow[i][1] <= slow[i + 1][1] + 1e-9 for i in range(len(slow) - 1)), "Over-damped: a creep")
        fixed = spring_keys(2.0, 1.0, start_ms=1000, fps=30, duration_ms=500)
        self.assertEqual((fixed[0][0], fixed[-1][0], fixed[-1][1]), (1000, 1500, 1.0))
        with self.assertRaisesRegex(ValueError, "stiffness"):
            spring_keys(0.0, 1.0, start_ms=0, fps=30, stiffness=0.0)

    def test_stagger_orders(self):
        self.assertEqual(stagger_offsets(3, 100), [0, 100, 200])
        self.assertEqual(stagger_offsets(3, 100, order="reverse"), [200, 100, 0])
        self.assertEqual(stagger_offsets(5, 100, order="centre"), [200, 100, 0, 100, 200])
        self.assertEqual(stagger_offsets(5, 100, order="edges"), [0, 100, 200, 100, 0])
        self.assertEqual(stagger_offsets(4, 100, order="centre"), [100, 0, 0, 100], "A pair in the middle starts together")
        shuffled = stagger_offsets(6, 50, order="random", seed=7)
        self.assertEqual(sorted(shuffled), [0, 50, 100, 150, 200, 250])
        self.assertEqual(shuffled, stagger_offsets(6, 50, order="random", seed=7), "Deterministic by seed")
        eased = stagger_offsets(5, 100, curve="Ease In")
        self.assertEqual((eased[0], eased[-1]), (0, 400))
        self.assertLess(eased[1] - eased[0], eased[4] - eased[3], "Ease In: close at first, spread at the end")
        rushed = stagger_offsets(5, 100, curve="Ease Out")
        self.assertGreater(rushed[1] - rushed[0], rushed[4] - rushed[3], "Ease Out: the other way round")
        self.assertEqual(stagger_offsets(1, 100), [0])
        with self.assertRaises(ValueError):
            stagger_offsets(3, 100, order="sideways")
        self.assertEqual(easing.shifted_keys([(0, 1.0), (100, 2.0)], 50), [(50, 1.0), (150, 2.0)])


class CommandTests(unittest.TestCase):
    def setUp(self):
        command_catalog.install_commands()
        self.editor, self.refs = command_fixtures.basic()

    def test_motion_preset_and_spring_on_the_fixture_with_undo(self):
        before = plain_data(self.editor.project)
        self.editor.apply_motion_preset(self.refs["v1b"], self.refs["transform"], "opacity", "Enter", 0.0, 1.0, 100)
        effect = self.editor.project.clip(self.refs["v1b"]).effects[0]
        keys = effect.keyframes["opacity"]
        self.assertEqual([(key.time_ms, key.value, key.interpolation) for key in keys],
                         [(100, 0.0, "cubic"), (550, 1.0, "cubic")])
        self.assertEqual(keys[0].curve, MOTION_PRESETS["Enter"]["curve"])
        self.assertEqual([key.time_ms for key in effect.keyframes["scale"]], [0, 2000], "Other parameters untouched")
        self.editor.apply_motion_preset(self.refs["v1b"], self.refs["transform"], "opacity", "Exit", 1.0, 0.0, 300, 200)
        self.assertEqual([key.time_ms for key in self.editor.project.clip(self.refs["v1b"]).effects[0].keyframes["opacity"]],
                         [100, 300, 500, 550], "Keys inside the new span are replaced, the others stay")
        self.editor.undo()
        self.editor.undo()
        self.assertEqual(plain_data(self.editor.project), before)
        self.editor.set_sequence_settings(width=1920, height=1080, fps="30000/1001")
        count = self.editor.apply_spring(self.refs["v1b"], self.refs["transform"], "scale", 0.5, 1.0, 0, 180.0, 10.0, 1.0)
        keys = self.editor.project.clip(self.refs["v1b"]).effects[0].keyframes["scale"]
        self.assertEqual(len(keys), count + 1, "The fixture's own key at 2000 ms, after the spring, stays")
        self.assertEqual([key.time_ms for key in keys][:4], [0, 33, 67, 100], "On the 29.97 frame grid")
        self.assertEqual((keys[0].value, keys[count - 1].value, keys[-1].time_ms), (0.5, 1.0, 2000))
        self.assertTrue(all(key.interpolation == "linear" for key in keys[:count]))
        self.assertLessEqual(max(key.value for key in keys), 5.0, "Clamped to the parameter's range")
        with self.assertRaisesRegex(ValueError, "animation"):
            self.editor.apply_motion_preset(self.refs["v1a"], self.refs["color"], "exposure", "Move", 0.0, 1.0, 0)

    def test_stagger_moves_every_key_of_each_clip_by_its_offset(self):
        transform = self.editor.add_effect(self.refs["v1a"], "transform")
        self.editor.set_keyframe(self.refs["v1a"], transform, "opacity", 0, 0.0)
        self.editor.set_keyframe(self.refs["v1a"], transform, "opacity", 400, 1.0)
        offsets = self.editor.stagger_animation([self.refs["v1b"], self.refs["v1a"]], 150, "forward")
        self.assertEqual(offsets, [0, 150])
        self.assertEqual([key.time_ms for key in self.editor.project.clip(self.refs["v1a"]).effects[-1].keyframes["opacity"]],
                         [150, 550])
        self.assertEqual([key.time_ms for key in self.editor.project.clip(self.refs["v1b"]).effects[0].keyframes["scale"]],
                         [0, 2000])
        self.editor.undo()
        self.assertEqual([key.time_ms for key in self.editor.project.clip(self.refs["v1a"]).effects[-1].keyframes["opacity"]],
                         [0, 400])
        with self.assertRaisesRegex(ValueError, "different clips"):
            self.editor.stagger_animation([self.refs["v1a"], self.refs["v1a"]], 100)

    def test_draw_on_fits_the_graphic_box_goes_first_and_keys_progress(self):
        graphic = self.editor.project.source(self.editor.project.clip(self.refs["title"]).source_id).graphic
        effect_id = self.editor.add_draw_on(self.refs["title"], 800, direction="clockwise", preset="Enter")
        clip = self.editor.project.clip(self.refs["title"])
        effect = clip.effects[0]
        self.assertEqual((effect.id, effect.kind, effect.params["direction"]), (effect_id, "draw_on", "clockwise"))
        self.assertAlmostEqual(effect.params["x"], graphic.x / 1920, places=4)
        self.assertAlmostEqual(effect.params["w"], graphic.width / 1920, places=4)
        self.assertAlmostEqual(effect.params["h"], graphic.height / 1080, places=4)
        keys = effect.keyframes["progress"]
        self.assertEqual([(key.time_ms, key.value) for key in keys], [(0, 0.0), (800, 1.0)])
        self.assertEqual(keys[0].curve, MOTION_PRESETS["Enter"]["curve"])
        video = self.editor.add_draw_on(self.refs["v1a"], 500)
        whole = next(effect for effect in self.editor.project.clip(self.refs["v1a"]).effects if effect.id == video)
        self.assertEqual((whole.params["x"], whole.params["y"], whole.params["w"], whole.params["h"]), (0.0, 0.0, 1.0, 1.0))
        self.assertEqual(self.editor.project.clip(self.refs["v1a"]).effects[0].id, video, "First in the list")
        with self.assertRaisesRegex(ValueError, "direction"):
            self.editor.add_draw_on(self.refs["title"], 500, direction="inside_out")
        with self.assertRaisesRegex(ValueError, "video track"):
            self.editor.add_draw_on(self.refs["a1clip"], 500)

    def test_the_catalog_and_the_menu_catalog_carry_the_commands(self):
        for command_id in ("keyframe.motion_preset", "keyframe.spring", "keyframe.stagger", "effect.draw_on"):
            spec = command_layer.get(command_id)
            self.assertTrue(spec.description and spec.use_when and spec.example.get("args"), command_id)
            editor, args = command_fixtures.prepare(spec)
            before = plain_data(editor.project)
            getattr(editor, spec.method)(**args)
            self.assertNotEqual(plain_data(editor.project), before, f"{command_id}'s example changes the project")
            editor.undo()
            self.assertEqual(plain_data(editor.project), before)
        for key in ("draw_on_reveal_over_time", "motion_preset_enter_exit_move_back_out", "spring_motion",
                    "remove_static_logo"):
            self.assertIn(key, UI_COMMANDS)


if __name__ == "__main__":
    unittest.main()
