"""A real colour correction AND a grade on the footage (the owner's review of 18 Nov 2026, step e; auto_colour.py,
craft_steps.colour_steps).

Before: only a gentle grey-world white balance (the frame's average), refused for a cast over 25 % - his IMG_7188
(a white turban at 247/224/168) got nothing - and turning a white turban blue on a warm wall (IMG_7232: the average
asked for R 0.93 / B 1.08 while the turban was neutral); the looks reached only the graphics, and "colorgrade the
videos" was read by nothing. Now:
- the cast is judged from white things (the brightest unsaturated patch, the same in every frame, on the warm-cool
  line of real light) and confirmed on skin; 90 % taken out when sure, 50 % of a moderate average cast when not;
- the footage gets a grade (natural, warm, cool, cinematic, calm, moody, vivid) from his words, the design's mood or
  the animations' motion look, halved when it would move the skin's hue more than SKIN_SHIFT;
- auto_colour.simulate gives the renderer's own pixels, so the skin check is the picture the owner sees.
Pictures are generated stills (no network, nothing from his data folder).
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import auto_colour  # noqa: E402
import command_catalog  # noqa: E402
import craft_steps  # noqa: E402
import media_engine as engine  # noqa: E402
from project import Editor, Project  # noqa: E402
import shot_match  # noqa: E402
from tests.test_craft_steps import brief_of, checked, playbook_for  # noqa: E402

WARM_CAST = (1 / 0.903, 1.0, 1 / 1.33)  # IMG_7188's light: his white turban filmed at 247/224/168.
WALL, COAT, TURBAN, SKIN = (215, 203, 188), (62, 46, 40), (220, 220, 220), (200, 150, 125)


def scene(cast=(1.0, 1.0, 1.0), *, turban=True, width=320, height=320, wall=WALL):
    """A talking-head still: a cream wall, a dark brown coat (the lower half), a white turban and a face, filmed
    under a light of ``cast`` (per channel)."""
    frame = np.empty((height, width, 3), dtype=float)
    frame[:] = wall
    frame[height // 2:] = COAT
    if turban:
        frame[int(height * 0.12):int(height * 0.3), int(width * 0.3):int(width * 0.7)] = TURBAN
    frame[int(height * 0.3):int(height * 0.48), int(width * 0.38):int(width * 0.62)] = SKIN
    return np.clip(frame * np.asarray(cast), 0, 255) / 255.0


def save(frame, path: Path) -> Path:
    data = np.ascontiguousarray(np.round(frame * 255).astype(np.uint8))
    image = QImage(data.data, data.shape[1], data.shape[0], data.shape[1] * 3, QImage.Format.Format_RGB888)
    image.save(str(path))
    return path


def reading(**extra):
    """A measure's reading with nothing to correct (the grade tests)."""
    return {"gain_r": 1.0, "gain_g": 1.0, "gain_b": 1.0, "source": "neutral", "sure": True, "cast": 0.0,
            "strength": 0.0, "why": "White in the picture is already neutral.", "skin": None, **extra}


def kinds(steps):
    return [(step.cmd, step.args.get("kind", "")) for step in steps]


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.root = Path(tempfile.mkdtemp(prefix="cutroom-auto-colour-"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.root, ignore_errors=True)

    def still(self, name, frame):
        """An editor with the still ``frame`` on V1 for 3 s (a 320x320 sequence)."""
        path = save(frame, self.root / f"{name}.png")
        editor = Editor(Project.new(name))
        editor.set_sequence_settings(width=320, height=320, fps=30)
        source = editor.add_source(engine.probe_media(path))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=3000)
        return Editor(editor.project)

    def rendered(self, project):
        path = engine.render_frame(project, 1000, self.root / f"frame-{id(project)}.png", height=320, overwrite=True)
        return auto_colour.pixels(path)


class CorrectionTests(Base):
    def test_a_strong_cast_is_judged_from_the_white_turban_and_taken_out(self):
        editor = self.still("warm", scene(WARM_CAST))
        project = editor.project
        brief = brief_of(project)
        notes = []
        with mock.patch.dict(craft_steps._MEASURED, {}, clear=True):
            steps = craft_steps.colour_steps(project, brief, playbook_for("calm_bayan", brief), notes)
        self.assertEqual([step.cmd for step in steps], ["effect.color_match"],
                         "A 33 % cast was refused by the old grey-world balance")
        params = steps[0].args["params"]
        self.assertAlmostEqual(params["gain_r"], 1 + (0.903 - 1) * 0.9, delta=0.02)
        self.assertAlmostEqual(params["gain_b"], 1 + (1.33 - 1) * 0.9, delta=0.04)
        self.assertIn("90 %", notes[0])
        before = self.rendered(project)
        scratch = checked(self, project, steps)
        after = self.rendered(scratch.project)
        box = (slice(int(320 * 0.15), int(320 * 0.27)), slice(int(320 * 0.35), int(320 * 0.65)))
        turban_before, turban_after = (np.median(image[box].reshape(-1, 3), axis=0) * 255 for image in (before, after))
        self.assertGreater(auto_colour.patch_error(turban_before), 50)
        self.assertLessEqual(auto_colour.patch_error(turban_after), 9, turban_after)
        face = (slice(int(320 * 0.33), int(320 * 0.45)), slice(int(320 * 0.42), int(320 * 0.58)))
        hue_before = float(auto_colour.hue_sat(before[face].reshape(-1, 3))[0].mean())
        hue_after = float(auto_colour.hue_sat(after[face].reshape(-1, 3))[0].mean())
        true_hue = 60 * (SKIN[1] - SKIN[2]) / (SKIN[0] - SKIN[2])  # The face under a neutral light: 20 degrees.
        self.assertGreater(hue_before - true_hue, 5, "The cast made the face more yellow")
        self.assertLess(abs(hue_after - true_hue), 2.5, (hue_before, hue_after))
        self.assertTrue(auto_colour.SKIN_HUE[0] <= hue_after <= auto_colour.SKIN_HUE[1], hue_after)

    def test_a_neutral_turban_on_a_warm_wall_is_left_alone(self):
        editor = self.still("neutral", scene())
        project = editor.project
        old = shot_match.auto_white_balance_params(project, project.clips[0].id)
        self.assertIsNotNone(craft_steps.gentle_balance(old), "The average alone asks for a correction")
        brief = brief_of(project)
        notes = []
        with mock.patch.dict(craft_steps._MEASURED, {}, clear=True):
            steps = craft_steps.colour_steps(project, brief, playbook_for("calm_bayan", brief), notes)
        self.assertEqual(steps, [], "The white turban says the light is neutral: nothing to turn blue")
        self.assertIn("already neutral", " ".join(notes))

    def test_not_sure_without_a_white_thing_half_of_a_moderate_cast_and_never_a_strong_one(self):
        garden = np.empty((320, 320, 3))  # Red, green and blue things and a face: nothing white anywhere.
        garden[:160, :160], garden[:160, 160:], garden[160:] = (200, 70, 60), (60, 170, 80), (60, 80, 170)
        garden[96:154, 122:198] = SKIN
        garden /= 255.0
        tinted = [np.clip(garden * np.array([1.12, 1.0, 0.9]), 0, 1)] * 3
        found = auto_colour.read_frames(tinted)
        self.assertEqual((found["source"], found["sure"], found["strength"]), ("grey world", False, 0.5))
        self.assertIn("Claude may confirm", found["why"])
        params = auto_colour.correction(found)
        self.assertAlmostEqual(params["gain_r"], 1 + (found["gain_r"] - 1) * 0.5, places=3)
        face = garden.copy()  # The face is the brightest calm colour: it is not taken for a white thing.
        face[:160] = (40 / 255, 30 / 255, 30 / 255)
        face[96:154, 122:198] = np.array(SKIN) / 255.0
        self.assertIsNotNone(auto_colour.neutral_patch(face))
        self.assertNotEqual(auto_colour.read_frames([face] * 3)["source"], "neutral")
        strong = [np.clip(garden * np.array([1.6, 1.0, 0.6]), 0, 1)] * 3
        found = auto_colour.read_frames(strong)
        self.assertEqual(found["strength"], 0.0, "A strong cast with nothing white is the scene's own colour")
        self.assertIsNone(auto_colour.correction(found))

    def test_a_green_or_purple_white_is_a_coloured_thing_not_the_light(self):
        green = scene(turban=True)
        green[int(320 * 0.12):int(320 * 0.3), int(320 * 0.3):int(320 * 0.7)] = np.array([190, 235, 185]) / 255
        patch = auto_colour.neutral_patch(green)
        self.assertIsNotNone(patch)
        self.assertFalse(auto_colour.plausible(patch["gains"]), patch)
        self.assertNotEqual(auto_colour.read_frames([green] * 3)["source"], "neutral")
        self.assertTrue(auto_colour.plausible((0.9, 1.0, 1.33)), "Warm light")
        self.assertTrue(auto_colour.plausible((1.1, 1.0, 0.85)), "Cool light")

    def test_frames_that_disagree_are_not_sure(self):
        warm, cool = scene(WARM_CAST), scene((0.85, 1.0, 1.15))
        found = auto_colour.read_frames([warm, cool, warm, cool])
        self.assertFalse(found["sure"])


class GradeTests(Base):
    def steps(self, words, *, look="", mood="", measure=None, style="calm_bayan"):
        editor = self.still("graded", scene())
        project = editor.project
        brief = brief_of(project, words)
        if mood:
            brief.instruction.mood = mood
            brief.instruction.intents.append("color_grade")
        notes = []
        steps = craft_steps.colour_steps(project, brief, playbook_for(style, brief), notes,
                                         measure=measure or (lambda *_: reading()), look=look)
        return project, steps, notes

    def test_colorgrade_in_his_words_grades_the_footage_visibly(self):
        project, steps, notes = self.steps("colorgrade the videos")
        self.assertEqual(kinds(steps), [("effect.apply_preset", "color_wheels"), ("effect.apply_preset", "color")])
        values = steps[1].args["params"]
        self.assertGreaterEqual(values["contrast"], 1.08)
        self.assertGreaterEqual(values["saturation"], 1.1)
        self.assertIn("colour grade on the footage", " ".join(notes))
        scratch = checked(self, project, steps)
        before, after = self.rendered(project), self.rendered(scratch.project)
        self.assertGreater(float(np.abs(after - before).mean()) * 255, 4.0, "A grade the owner can see")

    def test_the_look_comes_from_his_words_then_the_mood_then_the_motion_look(self):
        _project, steps, _notes = self.steps("cinematic look please")
        wheels = steps[0].args["params"]
        self.assertGreater(wheels["lift_b"], 0.0, "Teal shadows")
        self.assertGreater(wheels["gain_r"], 1.0, "Warm highlights")
        self.assertGreater(steps[1].args["params"]["contrast"], 1.05)
        _project, steps, notes = self.steps("", mood="warm")
        self.assertGreater(steps[-1].args["params"]["temperature"], 0.05)
        self.assertIn("mood is warm", " ".join(notes))
        _project, steps, notes = self.steps("color grade", look="glass_blue")
        self.assertLess(steps[-1].args["params"]["temperature"], 0.0, "Blue animations: a cool grade")
        self.assertEqual(auto_colour.choose_grade("", "", "calm", "", asked=True)[0], "calm")
        self.assertEqual(auto_colour.choose_grade("", "", "", "", asked=False), ("", ""), "Nothing asks")

    def test_no_grade_when_nothing_asks_and_the_owner_s_grade_stays(self):
        _project, steps, _notes = self.steps("")
        self.assertEqual(steps, [])
        editor = self.still("owner", scene())
        editor.add_effect(editor.project.clips[0].id, "color")
        brief = brief_of(editor.project, "colorgrade the videos")
        self.assertEqual(craft_steps.colour_steps(editor.project, brief, playbook_for("calm_bayan", brief), [],
                                                  measure=lambda *_: reading()), [])
        simple = brief_of(editor.project, "simple, no graphics")
        self.assertEqual(craft_steps.colour_steps(self.still("plain", scene()).project, simple,
                                                  playbook_for("warm_family", simple), [],
                                                  measure=lambda *_: reading()), [])

    def test_a_grade_that_would_change_the_skin_is_made_gentler(self):
        skin = np.tile(np.array(SKIN) / 255.0, (auto_colour.SKIN_MIN + 10, 1))
        strong = {"title": "too strong", "wheels": {"gain_b": 1.25, "lift_b": 0.06}, "color": {"temperature": -0.6}}
        with mock.patch.dict(auto_colour.GRADES, {"strong": strong}):
            fitted = auto_colour.fit_grade("strong", skin)
        self.assertEqual(fitted["scale"], 0.5)
        self.assertAlmostEqual(fitted["color"]["temperature"], -0.3)
        gentle = auto_colour.fit_grade("natural", skin)
        self.assertEqual(gentle["scale"], 1.0)
        self.assertLessEqual(abs(gentle["skin_shift"]), auto_colour.SKIN_SHIFT)
        for name in auto_colour.GRADES:  # Every grade keeps his skin natural.
            fitted = auto_colour.fit_grade(name, skin)
            self.assertLessEqual(abs(fitted["skin_shift"]), 2 * auto_colour.SKIN_SHIFT, name)
            for key, value in fitted["color"].items():
                low, high = craft_steps.LOOK_LIMITS[key]
                self.assertTrue(low <= value <= high, (name, key, value))

    def test_simulate_gives_the_renderer_s_pixels(self):
        frame = scene(WARM_CAST)
        editor = self.still("simulate", frame)
        grade = auto_colour.fit_grade("cinematic")
        clip_id = editor.project.clips[0].id
        editor.apply_effect_preset(clip_id, "color_wheels", grade["wheels"], {})
        editor.apply_effect_preset(clip_id, "color", grade["color"], {})
        rendered = self.rendered(editor.project).reshape(-1, 3)
        source = self.rendered(self.still("plain-sim", frame).project).reshape(-1, 3)
        expected = auto_colour.simulate(source, grade["wheels"], grade["color"])
        self.assertLessEqual(float(np.abs(rendered - expected).max()) * 255, 3.0)


class WordsTests(unittest.TestCase):
    def test_his_words(self):
        for words, look in (("colorgrade the videos", ""), ("cinematic", "cinematic"), ("warm colours", "warm"),
                            ("cool tone", "cool"), ("make it moody", "moody"), ("vibrant colours", "vivid"),
                            ("calm and peaceful", "calm"), ("sukoon wala", "calm")):
            self.assertTrue(auto_colour.grade_asked(words), words)
            self.assertEqual(auto_colour.look_in_words(words), look, words)
        for words in ("add captions", "cool effects", "remove the pauses"):
            self.assertFalse(auto_colour.grade_asked(words), words)


if __name__ == "__main__":
    unittest.main()
