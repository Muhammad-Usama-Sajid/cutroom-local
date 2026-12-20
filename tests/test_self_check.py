"""Vidu's self-check (self_check.py; the owner's decision 80, 17 Nov 2026): frames of its own draft go to the model
that sees them, which names what a professional would not accept and one fix Cutroom makes by itself."""

import os
from pathlib import Path
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import self_check
from auto_plan import Step


def steps():
    return [Step("captions.insert_template", {"payload": {}, "cues": []}, "captions", 0.8),
            Step("engine.render_layer", {"engine": "remotion", "composition": "b1v03/DayGrid", "start_ms": 40700,
                                         "props": {"title": "posting", "y": 0.2, "size": 0.46}}, "days", 0.8),
            Step("graphic.insert_ui_moment", {"moment": "media_card", "start_ms": 2000, "duration_ms": 2500,
                                              "params": {"titles": ["tutorials"], "y": 0.6}}, "card", 0.8),
            Step("graphic.insert_motion_overlay", {"preset": "text_pop", "text": "MAKE MONEY", "start_ms": 4400,
                                                   "duration_ms": 2200, "x": 0.5, "y": 0.18, "size": 0.12},
                 "words", 0.8)]


class SeeingModel:
    id, model, supports_images, last_usage = "claude_cli", "opus", True, None

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def complete_json(self, system, prompt, schema, **options):
        self.calls.append((prompt, options.get("images")))
        return self.answer


class SelfCheckTests(unittest.TestCase):
    def test_one_frame_inside_each_graphic_and_the_request_names_the_steps(self):
        times = self_check.frame_times(steps(), 54000)
        self.assertEqual([index for _at, index in times], [1, 2, 3], "every graphic, never the captions step")
        self.assertEqual(times[1][0], 2000 + int(0.6 * 2500))
        self.assertEqual(times[0][0], 40700 + 1800, "a render: after its count-up settled, not mid-count")
        text = self_check.request(times, steps(), "How can a video editor make money")
        self.assertIn("showing step 3 (graphic.insert_motion_overlay: MAKE MONEY)", text)
        self.assertIn("over the speaker's face or over the captions", text)
        self.assertIn("How can a video editor make money", text)

    def test_the_fixes_move_shrink_or_leave_out_and_keep_the_step_numbers(self):
        problems = [self_check.Problem(1, 1, "The calendar covers his eyes.", "move_down"),
                    self_check.Problem(2, 2, "The card is too big.", "smaller"),
                    self_check.Problem(3, 3, "The words cover his face.", "remove"),
                    self_check.Problem(3, 1, "Again.", "remove"),
                    self_check.Problem(1, -1, "Nothing to do.", "ok")]
        fixed, removed, notes = self_check.apply(steps(), problems)
        self.assertEqual(len(fixed), 4, "the step numbers stay")
        self.assertAlmostEqual(fixed[1].args["props"]["y"], 0.35)
        self.assertEqual(fixed[2].args["params"].get("size"), None, "no size to shrink: left as it is")
        self.assertEqual(removed, {3})
        self.assertEqual(len(notes), 2, "a fix that cannot be made writes no note")
        self.assertEqual(steps()[1].args["props"]["y"], 0.2, "the original steps are not changed")
        shrink, _removed, _notes = self_check.apply(steps(), [self_check.Problem(1, 1, "Too big.", "smaller")])
        self.assertAlmostEqual(shrink[1].args["props"]["size"], 0.368)

    def test_the_model_sees_the_frames_and_its_problems_are_read(self):
        model = SeeingModel({"problems": [{"frame": 1, "step": 1, "what": "Covers the eyes.", "fix": "move_down"},
                                          {"frame": 9, "step": 99, "what": "No such step.", "fix": "remove"},
                                          {"frame": 2, "step": 2, "what": "x", "fix": "explode"}]})
        project = mock.Mock(duration_ms=54000)
        with mock.patch.object(self_check, "render", side_effect=lambda _p, times, folder: [
                Path(folder) / f"check_{n}.png" for n in range(1, len(times) + 1)]):
            found = self_check.review(model, project, steps(), said="words")
        self.assertEqual(len(model.calls[0][1]), 3, "one picture per graphic")
        self.assertEqual([(item.step, item.fix) for item in found], [(1, "move_down"), (-1, "remove")])

    def test_a_model_that_cannot_see_or_fails_leaves_the_draft_as_it_is(self):
        blind = SeeingModel({})
        blind.supports_images = False
        self.assertEqual(self_check.review(blind, mock.Mock(duration_ms=1000), steps()), [])
        failing = SeeingModel({})
        failing.complete_json = mock.Mock(side_effect=RuntimeError("busy"))
        with mock.patch.object(self_check, "render", return_value=[]):
            self.assertEqual(self_check.review(failing, mock.Mock(duration_ms=54000), steps()), [])


if __name__ == "__main__":
    unittest.main()
