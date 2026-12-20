"""Faster animated titles (the owner's request of 14 Nov 2026: a 21-second vertical motion title exported at about
25 seconds a frame, "this is not practical"). Each change is compared with the old graph on the same project:

- Draw On with keyed progress: the progress of each frame is sampled once (no 24-step solve per pixel) -
  byte-identical pictures on the exact path and the fast path.
- Exports' still rasters hold only the box they draw in and are padded back to the canvas in the graph -
  byte-identical pictures; the faster PNG writer stores the very pixels Qt's writer stores.
- Sprite layers (sprite_layers.py, the fast path only): a still graphic's effects run on the box it can reach
  and it is overlaid there - the same pictures within a level or two on single edge pixels (the warp's sub-pixel
  rounding); a windowed render gives the same frames as the whole render.
- The encoder gets more threads above 1080p.
- A speed check with a generous budget, so it does not flake."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import graphics_renderer
import media_engine as engine
import sprite_layers
from effects import Graphic
from project import Editor, Project

CUBIC = [.34, 1.56, .64, 1.0]  # An overshooting ease, as the motion presets key it.


def decoded(path: Path, width: int, height: int) -> np.ndarray:
    ffmpeg, _ffprobe = engine.discover_tools()
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True, timeout=300).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(np.int16)


class SpriteLayerTests(unittest.TestCase):
    WIDTH, HEIGHT = 180, 320  # Vertical, like the owner's Shorts.

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import self_test
        self_test._load_fonts()
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-sprites-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "pattern.mp4"
        ffmpeg, _ffprobe = engine.discover_tools()
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=s={cls.WIDTH}x{cls.HEIGHT}:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast",
                        "-qp", "0", "-pix_fmt", "yuv444p", str(cls.source)], check=True, capture_output=True,
                       timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        patcher = mock.patch.object(engine, "RASTER_CACHE_DIR", self.root / f"rasters-{self.id().split('.')[-1]}")
        patcher.start()
        self.addCleanup(patcher.stop)

    # ---- projects -------------------------------------------------------------------------------------------
    def editor(self, *titles, seconds=1, size=None):
        """A video under titles; each title is a list of (effect kind, parameters, {parameter: [(ms, value)]})."""
        editor = Editor(Project.new("Sprite layers"))
        width, height = size or (self.WIDTH, self.HEIGHT)
        editor.set_sequence_settings(width=width, height=height, fps=30)
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, seconds * 1000)
        tracks = ["v2"]
        for number, effects in enumerate(titles):
            if number >= len(tracks):
                tracks.append(editor.add_track("Video"))
            title = editor.add_graphic(Graphic(kind="text", text=f"Word {number}", x=30, y=60 + 70 * number,
                                               width=120, height=50, font_size=26, color="#ffd54a",
                                               stroke_width=2.0, stroke_color="#202020"),
                                       tracks[number], 0, seconds * 1000)
            for kind, params, keys in effects:
                effect = editor.add_effect(title, kind)
                if params:
                    editor.update_effect(title, effect, params)
                for parameter, points in keys.items():
                    for at, value in points:
                        editor.set_keyframe(title, effect, parameter, at, value, "cubic", CUBIC)
        return editor.project

    def motion_titles(self, size=None):
        return self.editor(
            [("blur", {"radius": 3}, {}),
             ("transform", {}, {"scale": [(0, .4), (300, 1.15), (500, 1.0)], "rotation": [(0, -12), (400, 0)],
                                "y": [(0, -120), (450, 0)], "opacity": [(0, 0), (200, 1)]})],
            [("draw_on", {"direction": "left_to_right", "x": .1, "y": .3, "w": .8, "h": .3},
              {"progress": [(100, 0), (700, 1)]}),
             ("transform", {}, {"y": [(0, 60), (500, 0)], "opacity": [(0, 0), (300, 1)]}),
             ("fade", {"out_ms": 200}, {})],
            [("glow", {"threshold": .4, "radius": 4, "intensity": .6}, {}),
             ("transform", {"scale": .9, "rotation": 6.0, "x": 10}, {}),
             ("fade", {"in_ms": 250}, {})],
            [("draw_on", {"direction": "clockwise", "x": .1, "y": .5, "w": .8, "h": .3},
              {"progress": [(0, 0), (600, 1)]}),
             ("blur", {"radius": 2}, {}),
             ("transform", {}, {"x": [(0, -90), (500, 0)], "scale": [(0, .6), (400, 1.0)]})], size=size)

    # ---- renders --------------------------------------------------------------------------------------------
    def render(self, project, name, *, fast, new, window=None, reveal=None, pops=None, height=None):
        """Lossless frames of a render with the new graph (``new``) or the old one; the graph text is kept.
        ``pops``: Transforms that only move and scale drawn as a resize (decision 66; default ``new``);
        ``height``: render at that height (titles drawn at that size with ``new``)."""
        graphs = []
        real = engine._build_graph

        def keep(*args, **kwargs):
            result = real(*args, **kwargs)
            if not kwargs.get("namespace"):
                graphs.append(result[1])
            return result
        target = self.root / f"{name}.nut"
        with mock.patch.object(sprite_layers, "ENABLED", new), mock.patch.object(engine, "DRAW_ON_PER_FRAME", new), \
                mock.patch.object(engine, "CROPPED_RASTERS", new), mock.patch.object(engine, "_build_graph", keep), \
                mock.patch.object(engine, "REVEAL_PER_FRAME", new if reveal is None else reveal), \
                mock.patch.object(sprite_layers, "SCALE_POPS", new if pops is None else pops), \
                mock.patch.object(engine, "RASTERS_AT_RENDER_SIZE", new):
            engine.render_project(project, target, overwrite=True, intermediate=True, fast=fast, frame_window=window,
                                  sound=False, height=height)
        size = ((project.width, project.height) if height is None else
                (round(project.width * height / project.height / 2) * 2, height))
        return decoded(target, *size), graphs[-1]

    # ---- Draw On ----------------------------------------------------------------------------------------------
    def test_keyed_draw_on_is_sampled_per_frame_with_identical_pictures(self):
        project = self.editor(
            [("draw_on", {"direction": "left_to_right", "x": .1, "y": .2, "w": .8, "h": .4},
              {"progress": [(100, 0), (600, 1)]})],
            [("draw_on", {"direction": "clockwise", "x": .1, "y": .4, "w": .8, "h": .3},
              {"progress": [(0, 0), (500, 1)]})])
        for fast in (False, True):
            with self.subTest(fast=fast):
                old, old_graph = self.render(project, f"drawon-old-{fast}", fast=fast, new=False)
                new, new_graph = self.render(project, f"drawon-new-{fast}", fast=fast, new=True)
                self.assertIn("while(", old_graph, "Before: the keyed progress was solved per pixel")
                self.assertNotIn("while(", new_graph, "Now: no solve inside any per-pixel formula")
                self.assertIn("lutrgb=a=0:enable=", new_graph, "Frames before the reveal show nothing")
                self.assertEqual(old.shape, new.shape)
                self.assertEqual(int(np.abs(old - new).max()), 0, "The same pictures")
                self.assertGreater(int(np.abs(new[3] - new[20]).max()), 0, "The reveal moves")

    def test_a_typewriter_reveal_is_worked_out_per_frame_with_identical_pictures(self):
        project = self.editor([("transform", {}, {"y": [(0, 40), (500, 0)]})], [])
        for source in project.sources:
            if source.media_type == "Graphic":
                source.graphic.text = "Typed words\nsecond line"
                source.graphic.reveal_cps = 24.8
        for fast in (False, True):
            with self.subTest(fast=fast):
                old, old_graph = self.render(project, f"typed-old-{fast}", fast=fast, new=False)
                expression, _graph = self.render(project, f"typed-expression-{fast}", fast=fast, new=True,
                                                 reveal=False, pops=False)
                new, new_graph = self.render(project, f"typed-new-{fast}", fast=fast, new=True, pops=False)
                self.assertIn("if(gte(ld(0)", old_graph, "Before: the character count was tested per pixel")
                self.assertNotIn("if(gte(ld(0)", new_graph)
                self.assertEqual(int(np.abs(old - new).max()), 0, "The same pictures")
                self.assertEqual(int(np.abs(old - expression).max()), 0, "The expression on a sprite box too")
                self.assertGreater(int(np.abs(new[2] - new[25]).max()), 0, "The words appear")
                if fast:
                    self.assertRegex(new_graph, r"setsar=1,crop=\d+:\d+:\d+:\d+,tpad=", "Typed titles are sprites too")

    def test_from_centre_on_a_wide_band_opens_along_its_long_side(self):
        """The owner's report (15 Nov): "From centre" on a wide band showed a round hole; a band now opens from its
        centre line to both ends (full height at once), a tall box up and down, a squarish one still as a circle."""
        from effects import Effect

        def alpha(width, height, progress, points):
            effect = Effect("d", "draw_on", params={"direction": "from_centre", "progress": progress, "softness": 0.0})
            values = {**engine.EFFECT_SPECS["draw_on"]["defaults"], **effect.params}
            chain = ",".join(engine._draw_on_filters(effect, values, 0, 1.0, width, height))
            ffmpeg, _ffprobe = engine.discover_tools()
            raw = subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"color=c=white:s={width}x{height}:d=0.1",
                                  "-vf", f"format=gbrap,{chain},format=rgba", "-frames:v", "1", "-f", "rawvideo",
                                  "-"], capture_output=True, check=True, timeout=60).stdout
            frame = np.frombuffer(raw, np.uint8).reshape(height, width, 4)
            return [int(frame[y, x, 3]) for x, y in points]
        self.assertEqual(alpha(64, 32, .3, [(32, 1), (32, 30), (50, 16)]), [255, 255, 0], "A band: full height")
        self.assertEqual(alpha(32, 64, .3, [(1, 32), (30, 32), (16, 50)]), [255, 255, 0], "A tall box: full width")
        self.assertEqual(alpha(40, 32, .3, [(20, 16), (20, 1)]), [255, 0], "Squarish: still a circle")

    def test_particles_fill_the_field_from_the_first_frame_and_spread_is_only_the_width(self):
        """The owner's report (15 Nov): the particle field started empty, and Spread also moved where particles
        start (a narrow field started lower). Now every particle is on its way at time 0 and they start at the top
        edge whatever the spread; the spread sets the width they are born across."""
        from graphics_renderer import particles_at
        snow = Graphic(kind="particles", text="", x=0, y=0, width=400, height=300, color="#ffffff",
                       particle_count=60, particle_speed=50, particle_gravity=0, particle_life=4.0, particle_spread=0.4)
        self.assertEqual(len(particles_at(snow, 0.0)), 60, "Every particle is on its way at the first frame")
        starts = particles_at(snow, 0.0)
        self.assertTrue(all(120 - 60 <= x <= 280 + 60 for x, _y, _a, _c, _j in starts), "Born across 40 % of the width")
        born = [particles_at(snow, (index / 60) * 4000.0)[index] for index in range(60)]
        self.assertTrue(all(abs(y) < 1e-6 for _x, y, _a, _c, _j in born), "Each starts at the top edge")

    def test_noise_drawn_at_the_export_size_is_the_same_field(self):
        """Decision 66 (a) for noise: drawn at the export size, the texture samples the same field at the export's
        pixels (it cost 5.4 s a frame at 2160 x 4096 computed in full) - within the preview tolerance of the full
        texture shrunk."""
        import cv2
        import self_test
        noise = Graphic(kind="noise", text="", x=0, y=0, width=360, height=640, color="#102040",
                        gradient_color="#f0e0a0", noise_scale=60.0, noise_octaves=3, noise_speed=40.0)
        full = self.root / "noise-full.png"
        small = self.root / "noise-small.png"
        graphics_renderer.render_graphic(noise, 360, 640, full, 500.0)
        graphics_renderer.render_graphic(noise, 180, 320, small, 500.0, logical=(360, 640))
        shrunk = cv2.resize(cv2.imread(str(full), cv2.IMREAD_COLOR), (180, 320), interpolation=cv2.INTER_AREA)
        drawn = cv2.imread(str(small), cv2.IMREAD_COLOR)
        self.assertEqual(drawn.shape, shrunk.shape)
        self.assertLessEqual(self_test._block_difference(drawn, shrunk), self_test.PREVIEW_TOLERANCE)
        values = graphics_renderer.noise_values(90, 160, 30.0, 2, 3, logical=(360, 640))
        self.assertEqual(values.shape, (160, 90), "The field sampled at the small size's pixels")

    def test_a_long_reveal_keeps_the_expression(self):
        project = self.editor([("draw_on", {}, {"progress": [(0, 0), (900, 1)]})])
        clip = next(c for c in project.clips if project.source(c.source_id).media_type == "Graphic")
        with mock.patch.object(engine, "DRAW_ON_FRAME_LIMIT", 5):
            self.assertIsNone(engine._draw_on_frames(clip.effects[0], clip, project, 180, 320, "fx", "30", None))
        filters = engine._draw_on_frames(clip.effects[0], clip, project, 180, 320, "fx", "30", None)
        self.assertGreater(len(filters), 5)
        self.assertTrue(all(":enable='eq(floor(t*(30)+0.5)," in item for item in filters if "geq" in item))

    # ---- cropped rasters ----------------------------------------------------------------------------------
    def test_cropped_rasters_hold_their_box_and_give_identical_pictures(self):
        graphic = Graphic(kind="text", text="Box", x=40, y=100, width=100, height=60, font_size=30, color="#ffffff")
        full, boxed = self.root / "full.png", self.root / "boxed.png"
        graphics_renderer.render_graphic(graphic, self.WIDTH, self.HEIGHT, full)
        graphics_renderer.render_graphic(graphic, self.WIDTH, self.HEIGHT, boxed, crop=True)
        x, y, w, h, canvas_w, canvas_h = graphics_renderer.read_canvas_box(boxed)
        self.assertEqual((canvas_w, canvas_h), (self.WIDTH, self.HEIGHT))
        self.assertLess(w * h, self.WIDTH * self.HEIGHT / 4, "Only the drawn box is stored")
        self.assertIsNone(graphics_renderer.read_canvas_box(full), "A whole-canvas raster says nothing")
        whole = QImage(str(full)).convertToFormat(QImage.Format.Format_RGBA8888)
        self.assertEqual(QImage(str(boxed)).convertToFormat(QImage.Format.Format_RGBA8888),
                         whole.copy(x, y, w, h), "The box holds the very pixels Qt's writer stores")
        fast = self.root / "fast.png"
        graphics_renderer.render_graphic(graphic, self.WIDTH, self.HEIGHT, fast, fast_write=True)
        self.assertEqual(QImage(str(fast)).convertToFormat(QImage.Format.Format_RGBA8888), whole)
        project = self.editor([("color", {"exposure": .3}, {})], [("transform", {"scale": 1.2, "rotation": 8}, {})])
        for fast_path in (False, True):
            with self.subTest(fast=fast_path), mock.patch.object(sprite_layers, "ENABLED", False):
                old, _graph = self.render(project, f"crop-old-{fast_path}", fast=fast_path, new=False)
                with mock.patch.object(engine, "CROPPED_RASTERS", True):
                    target = self.root / f"crop-new-{fast_path}.nut"
                    engine.render_project(project, target, overwrite=True, intermediate=True, fast=fast_path,
                                          sound=False)
                new = decoded(target, self.WIDTH, self.HEIGHT)
                self.assertEqual(int(np.abs(old - new).max()), 0)

    # ---- sprite layers --------------------------------------------------------------------------------------
    def test_sprite_layers_match_the_whole_canvas(self):
        project = self.motion_titles()
        old, old_graph = self.render(project, "sprite-old", fast=True, new=False)
        new, new_graph = self.render(project, "sprite-new", fast=True, new=True, pops=False)
        cut = [part for part in new_graph.split(";\n") if "]crop=" in part and "tpad" in part]
        self.assertEqual(len(cut), 4, "Every title is cut to its box before it is cloned")
        self.assertFalse([part for part in old_graph.split(";\n") if "]crop=" in part and "tpad" in part])
        self.assertEqual(old_graph.count("overlay=x=0:y=0"), 5, "Before: every layer covered the whole canvas")
        self.assertEqual(old.shape, new.shape)
        difference = np.abs(old - new)
        stats = (float(difference.mean()), int((difference > 2).sum()), int(difference.max()))
        self.assertLessEqual(stats[0], 0.02, f"On average the same {stats}")
        self.assertLessEqual(stats[1], difference.size // 2000, f"A few edge samples at most {stats}")
        self.assertLessEqual(stats[2], 24, stats)

    def worst_area(self, a, b) -> float:
        """The Self-Test's preview measure (self_test._block_difference, PREVIEW_TOLERANCE): the largest grey
        difference of its 32 x 18 areas, over all frames."""
        import self_test
        return max(self_test._block_difference(x.astype(np.uint8)[:, :, ::-1], y.astype(np.uint8)[:, :, ::-1])
                   for x, y in zip(a, b))

    def test_moves_and_scale_pops_are_a_resize_within_the_preview_tolerance(self):
        """Decision 66 (b): a keyed Transform that only moves and scales is a resize of the box and a moving
        overlay, not the warp; the pictures stay within the paused-frame-against-export tolerance (measured as the
        Self-Test measures it: a 640 x 360 frame in 20 x 20 px areas). The overlay lands on whole pixels, so a
        sliding title is up to half a pixel from the warp's place."""
        import self_test
        project = self.motion_titles(size=(640, 360))
        old, _old_graph = self.render(project, "pops-old", fast=True, new=False)
        new, new_graph = self.render(project, "pops-new", fast=True, new=True)
        self.assertEqual(new_graph.count(":eval=frame:flags=bilinear"), 2, "The two titles that only move and scale")
        self.assertEqual(new_graph.count("perspective="), 2 * 1, "The turning title keeps the warp (picture + alpha)")
        self.assertRegex(new_graph, r"overlay=x='[^']*\(t-0\)\*1000")
        self.assertEqual(old.shape, new.shape)
        self.assertLessEqual(self.worst_area(old, new), self_test.PREVIEW_TOLERANCE)
        self.assertGreater(int(np.abs(new[2] - new[20]).max()), 0, "The titles move")

    def test_animated_graphics_are_drawn_at_the_export_size_within_the_preview_tolerance(self):
        """Decision 66 (a): a 360 x 640 sequence exported at 180 x 320 draws its particle frames at 180 x 320 (not at
        the sequence size and shrunk on every frame); paused frames draw the same way and still match the export.
        A still title keeps its size (drawn once, cut to its box, fitted once)."""
        import cv2
        import self_test
        editor = Editor(Project.new("Drawn at size"))
        editor.set_sequence_settings(width=360, height=640, fps=30)
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 1000)
        editor.add_graphic(Graphic(kind="particles", text="", x=0, y=0, width=360, height=640, color="#ffd54a",
                                   gradient_color="#ffffff", particle_count=150, particle_size=8.0), "v2", 0, 1000)
        project = editor.project
        old, _old_graph = self.render(project, "size-old", fast=True, new=False, height=320)
        new, graph = self.render(project, "size-new", fast=True, new=True, height=320)
        frames = sorted(Path(engine.RASTER_CACHE_DIR).glob("seq-*/f000010.png"))
        sizes = {cv2.imread(str(path), cv2.IMREAD_UNCHANGED).shape[:2] for path in frames}
        self.assertEqual(sizes, {(640, 360), (320, 180)}, "Before: sequence size; now: the export's size")
        self.assertLessEqual(self.worst_area(old, new), self_test.PREVIEW_TOLERANCE)
        self.assertGreater(int(np.abs(new[3] - new[25]).max()), 0, "The particles move")
        # Paused frames draw their particle picture at their own size too, and change no more than the export did.
        # (Paused PNG against the 4:2:0 export of tiny coloured dots differs by 12-14 here before and after alike.)
        for frame_index in (3, 15, 25):
            pictures = []
            for drawn_at_size in (False, True):
                paused = self.root / f"size-paused-{frame_index}-{drawn_at_size}.png"
                with mock.patch.object(engine, "RASTERS_AT_RENDER_SIZE", drawn_at_size):
                    engine.render_frame(project, round(frame_index * 1000 / 30), paused, height=320, overwrite=True)
                pictures.append(cv2.imread(str(paused), cv2.IMREAD_COLOR))
            self.assertLessEqual(self_test._block_difference(*pictures), self_test.PREVIEW_TOLERANCE, frame_index)
        singles = {cv2.imread(str(path), cv2.IMREAD_UNCHANGED).shape[:2]
                   for path in Path(engine.RASTER_CACHE_DIR).glob("raster-*.png")}
        self.assertIn((320, 180), singles, "The paused particle picture is drawn at the paused frame's size")

    def test_a_windowed_sprite_render_gives_the_frames_of_the_whole_render(self):
        project = self.motion_titles()
        whole, _graph = self.render(project, "window-whole", fast=True, new=True)
        part, graph = self.render(project, "window-part", fast=True, new=True, window=(9, 21))
        self.assertIn("]crop=", graph)
        self.assertEqual(int(np.abs(whole[9:21] - part).max()), 0)

    def test_the_plan_keeps_the_whole_canvas_for_what_it_does_not_understand(self):
        project = self.editor([("mask", {"x": .2}, {})], [("transform", {}, {"scale": [(0, 1), (500, 2)]})])
        titles = [c for c in project.clips if project.source(c.source_id).media_type == "Graphic"]
        drawn = (40, 100, 120, 140, self.WIDTH, self.HEIGHT)
        self.assertIsNone(sprite_layers.plan(titles[0].effects, 0, titles[0], project, 180, 320, drawn), "A mask")
        box = sprite_layers.plan(titles[1].effects, 0, titles[1], project, 180, 320, drawn)
        self.assertIsNotNone(box)
        x, y, w, h = box
        self.assertTrue(x % 2 == 0 and y % 2 == 0 and w % 2 == 0 and h % 2 == 0)
        # Scale 2 about the canvas centre (90, 160): the drawn box maps to (-10, 40)-(150, 120), clipped to the canvas.
        self.assertLessEqual(x, 0)
        self.assertLessEqual(y, 40 - sprite_layers.MARGIN)
        self.assertGreaterEqual(x + w, 150)
        self.assertGreaterEqual(y + h, 120 + sprite_layers.MARGIN)
        with mock.patch.object(sprite_layers, "ENABLED", False):
            self.assertIsNone(sprite_layers.plan(titles[1].effects, 0, titles[1], project, 180, 320, drawn))

    # ---- encoder and speed --------------------------------------------------------------------------------
    def test_the_encoder_gets_more_threads_above_1080p(self):
        self.assertEqual(engine.encoder_threads(1920, 1080), 2)
        self.assertEqual(engine.encoder_threads(1080, 1920), 2)
        with mock.patch.object(engine.os, "cpu_count", return_value=12):
            self.assertEqual(engine.encoder_threads(2160, 4096), 16)
            self.assertEqual(engine.encoder_threads(1080, 2048), 16)
        with mock.patch.object(engine.os, "cpu_count", return_value=1):
            self.assertEqual(engine.encoder_threads(2160, 4096), 2)

    def test_a_picture_too_small_for_the_hardware_encoder_is_encoded_in_software(self):
        """hardware.MIN_SIZE: h264_nvenc refuses pictures under 145 x 49 (a 64 x 36 render failed)."""
        self.assertFalse(engine._encoder_fits("h264_nvenc", "h264", 64, 36))
        self.assertTrue(engine._encoder_fits("h264_nvenc", "h264", 1080, 1920))
        self.assertTrue(engine._encoder_fits("h264_nvenc", "h264"), "No size given: as before")
        self.assertTrue(engine._encoder_fits("h264_qsv", "h264", 64, 36), "No known limit")

    def test_an_animated_title_exports_quickly(self):
        """Six titles like the owner's (Draw On, keyed Transform, Blur) over a video, 1 second at 540 x 1024: the old
        graph took about 3 s a frame here; the budget is very generous so a busy PC does not fail it."""
        editor = Editor(Project.new("Speed"))
        editor.set_sequence_settings(width=540, height=1024, fps=30)
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 1000)
        track = "v2"
        for number in range(6):
            if number:
                track = editor.add_track("Video")
            title = editor.add_graphic(Graphic(kind="text", text=f"Word {number}", x=60, y=100 + 140 * number,
                                               width=420, height=110, font_size=72, color="#ffffff"), track, 0, 1000)
            draw = editor.add_effect(title, "draw_on")
            editor.set_keyframe(title, draw, "progress", 0, 0.0, "cubic", CUBIC)
            editor.set_keyframe(title, draw, "progress", 700, 1.0, "cubic", CUBIC)
            editor.update_effect(title, editor.add_effect(title, "blur"), {"radius": 3})
            move = editor.add_effect(title, "transform")
            for at, scale in ((0, .5), (300, 1.1), (500, 1.0)):
                editor.set_keyframe(title, move, "scale", at, scale, "cubic", CUBIC)
            editor.set_keyframe(title, move, "opacity", 0, 0.0)
            editor.set_keyframe(title, move, "opacity", 200, 1.0)
        start = time.perf_counter()
        engine.render_project(editor.project, self.root / "speed.mp4", overwrite=True, fast=True, sound=False)
        self.assertLess(time.perf_counter() - start, 60.0, "30 frames well under 2 s each")


if __name__ == "__main__":
    unittest.main()
