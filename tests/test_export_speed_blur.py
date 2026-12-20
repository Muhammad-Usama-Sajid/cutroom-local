"""A keyed Gaussian Blur (16 Nov 2026: the blur-to-sharp opening): the radius can be keyed, the export samples it
on every frame (one gblur per stretch of the same radius, a radius of 0 passes the frame untouched), a paused
frame or a render part gives the same frames as the whole render, on the exact and the fast path."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import media_engine as engine
from project import Editor, Project
from tests.test_export_speed import decoded, make_clip


class KeyedBlurTests(unittest.TestCase):
    WIDTH, HEIGHT = 180, 320

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-keyed-blur-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "pattern.mp4"
        make_clip(cls.source, f"{cls.WIDTH}x{cls.HEIGHT}", 1.2)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def project(self, keyed=True):
        editor = Editor(Project.new("Blur to sharp"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        clip = editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 1000)
        if keyed:
            effect = editor.add_effect(clip, "blur")
            editor.set_keyframe(clip, effect, "radius", 0, 8.0, "ease_in_out")
            editor.set_keyframe(clip, effect, "radius", 500, 0.0, "linear")
        return editor.project

    def render(self, project, name, *, fast, window=None):
        target = self.root / f"{name}.nut"
        engine.render_project(project, target, overwrite=True, intermediate=True, fast=fast, frame_window=window,
                              sound=False)
        return decoded(target, self.WIDTH, self.HEIGHT)

    def test_the_blur_radius_can_be_keyed(self):
        project = self.project()
        keys = project.clips[0].effects[0].keyframes["radius"]
        self.assertEqual([(key.time_ms, key.value) for key in keys], [(0, 8.0), (500, 0.0)])

    def test_blur_to_sharp_opens_blurred_and_ends_on_the_untouched_picture(self):
        plain = self.render(self.project(keyed=False), "plain", fast=False)
        for fast in (False, True):
            with self.subTest(fast=fast):
                frames = self.render(self.project(), f"keyed-{fast}", fast=fast)
                self.assertEqual(frames.shape, plain.shape)
                away = [float(np.abs(frames[n] - plain[n]).mean()) for n in (0, 6, 12)]
                self.assertGreater(away[0], 10, "The first frame is blurred")
                self.assertTrue(away[0] > away[1] > away[2] > 0, f"It sharpens {away}")
                self.assertEqual(int(np.abs(frames[20:] - plain[20:]).max()), 0, "Sharp: the very picture")

    def test_a_render_part_and_a_paused_frame_match_the_whole_render(self):
        project = self.project()
        whole = self.render(project, "whole", fast=False)
        part = self.render(project, "part", fast=False, window=(4, 10))
        self.assertEqual(int(np.abs(whole[4:10] - part).max()), 0, "A part gives the frames of the whole render")
        single = self.render(project, "single", fast=False, window=(6, 7))
        self.assertEqual(int(np.abs(whole[6] - single[0]).max()), 0, "One frame: the radius sampled at its time")
        graph = engine._build_graph(project, self.WIDTH, self.HEIGHT, include_audio=False)[1]
        self.assertIn(":enable='between(floor(t*(30)+0.5),0,", graph, "One gblur per stretch, gated")

    def test_a_long_changing_blur_follows_a_curve_instead(self):
        project = self.project()
        whole = self.render(project, "curve-frames", fast=False)
        with mock.patch.object(engine, "BLUR_RUN_LIMIT", 2):
            graph = engine._build_graph(project, self.WIDTH, self.HEIGHT, include_audio=False)[1]
            self.assertIn("sendcmd=c='0-1000000000 [expr] gblur@", graph)
            curve = self.render(project, "curve", fast=False)
        self.assertEqual(curve.shape, whole.shape)
        self.assertLessEqual(float(np.abs(curve - whole).mean()), 0.5, "Close to the sampled radius")
        self.assertEqual(int(np.abs(curve[20:] - whole[20:]).max()), 0, "Sharp at the end")


if __name__ == "__main__":
    unittest.main()
