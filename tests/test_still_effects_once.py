"""A still's effects that give the same picture on every frame run once, before the still is cloned (plan v2 B4
part 2: a title with Glow and Drop Shadow cost 134 ms of every exported frame, computed again for each cloned
frame; benchmarks/engine_profile.py "title").

The frames are compared byte for byte with the old order (effects after the clone): exact and fast exports, a
windowed fast render (live playback's path) and a paused frame. Effects that read the clock (fade, grain, shake,
keyframes), a spoken-word highlight and a typewriter reveal keep the old graph exactly."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import media_engine as engine
from effects import Graphic
from project import Editor, Project


def frames(path: Path, width: int, height: int) -> np.ndarray:
    """Every frame of the file as rows of its own yuv420p samples."""
    ffmpeg, _ffprobe = engine.discover_tools()
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"],
                         capture_output=True, check=True, timeout=300).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, width * height * 3 // 2)


class StillEffectsOnceTests(unittest.TestCase):
    WIDTH, HEIGHT = 320, 180

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import self_test
        self_test._load_fonts()
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-still-once-")
        cls.root = Path(cls.temporary.name)
        cls.raster_dir, engine.RASTER_CACHE_DIR = engine.RASTER_CACHE_DIR, cls.root / "rasters"
        cls.source = cls.root / "pattern.mp4"
        ffmpeg, _ffprobe = engine.discover_tools()
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=s={cls.WIDTH}x{cls.HEIGHT}:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast",
                        "-qp", "0", "-pix_fmt", "yuv444p", str(cls.source)], check=True, capture_output=True,
                       timeout=120)
        cls.flag = engine.STILL_EFFECTS_ONCE

    @classmethod
    def tearDownClass(cls):
        engine.STILL_EFFECTS_ONCE = cls.flag
        engine.RASTER_CACHE_DIR = cls.raster_dir
        cls.temporary.cleanup()

    def setUp(self):
        engine.STILL_EFFECTS_ONCE = True

    def editor(self, *titles, video=True, seconds=2):
        """A video under one or more titles; ``titles`` are lists of (effect kind, parameters)."""
        editor = Editor(Project.new("Still effects once"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        if video:
            editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, seconds * 1000)
        tracks = ["v2"]
        for number, effects in enumerate(titles):
            if number >= len(tracks):
                tracks.append(editor.add_track("Video"))
            title = editor.add_graphic(Graphic(kind="text", text=f"Title {number} with a glow", x=20, y=40 + 50 * number,
                                               width=280, height=40, font_size=22, color="#ffffff"),
                                       tracks[number], 0, seconds * 1000)
            for kind, params in effects:
                editor.update_effect(title, editor.add_effect(title, kind), params)
        return editor

    def exported(self, project, name, *, fast, window=None):
        path = engine.render_project(project, self.root / f"{name}.nut", overwrite=True, intermediate=True,
                                     fast=fast, frame_window=window)
        return frames(path, self.WIDTH, self.HEIGHT)

    def both_orders(self, render):
        engine.STILL_EFFECTS_ONCE = False
        before = render("before")
        engine.STILL_EFFECTS_ONCE = True
        return before, render("after")

    def graph(self, project, **options):
        _arguments, graph = engine._build_graph(project, self.WIDTH, self.HEIGHT, include_audio=False, **options)
        return graph

    def test_the_effects_run_before_the_clone_and_the_old_order_stays_available(self):
        project = self.editor([("glow", {"threshold": .5, "radius": 6, "intensity": .6}), ("drop_shadow", {})]).project
        graph = self.graph(project)
        still = next(part for part in graph.split(";\n") if "select=eq(n" in part)
        self.assertNotIn("tpad=", still, "The one picture is fitted, nothing more")
        glow = next(part for part in graph.split(";\n") if "gblur" in part and "screen" in part)
        # The still's clone (stop_duration); a moving clip's two-frame hold at its end is "stop=2" (18 Nov 2026).
        clone = next(part for part in graph.split(";\n") if "tpad=stop_mode=clone:stop_duration" in part)
        self.assertLess(graph.index(glow), graph.index(clone), "The effects run on the one picture, then it is cloned")
        self.assertRegex(clone, r"\]tpad=stop_mode=clone:stop_duration=[\d.]+,trim=duration=[\d.]+,fps=30\[still")
        engine.STILL_EFFECTS_ONCE = False
        old = self.graph(project)
        still = next(part for part in old.split(";\n") if "select=eq(n" in part)
        self.assertIn("tpad=", still, "Before: cloned first, the effects on every clone")

    def test_exported_frames_are_byte_identical_exact_fast_and_windowed(self):
        heavy = [("glow", {"threshold": .4, "radius": 5, "intensity": .7}), ("drop_shadow", {"distance": 6, "blur": 3}),
                 ("color", {"exposure": .2, "saturation": 1.2}), ("transform", {"scale": .9, "rotation": 4.0, "x": 12}),
                 ("blur", {"radius": 1.5}), ("vignette", {"amount": .5}),
                 ("mask", {"x": .1, "y": .1, "w": .8, "h": .8, "feather": 8})]
        light = [("crop", {"left": .05, "right": .05}), ("lens", {"curvature": .3}), ("stylize", {"look": "sepia", "amount": .6}),
                 ("spotlight", {"x": .2, "y": .1, "w": .6, "h": .8}), ("flip", {"horizontal": True}),
                 ("white_balance", {"red": 1.1, "blue": .9}), ("sharpen", {"amount": .5}), ("pixelate", {"block": 3})]
        project = self.editor(heavy, light, seconds=1).project
        for label, fast, window in (("exact", False, None), ("fast", True, None), ("fast_window", True, (10, 25))):
            with self.subTest(render=label):
                before, after = self.both_orders(
                    lambda name: self.exported(project, f"{label}-{name}", fast=fast, window=window))
                self.assertEqual(before.shape, after.shape)
                self.assertTrue(np.array_equal(before, after),
                                f"{label}: {int(np.count_nonzero(before != after))} samples differ")
                self.assertGreaterEqual(before.shape[0], 15)

    def test_a_paused_frame_is_unchanged(self):
        project = self.editor([("glow", {"threshold": .4, "radius": 5, "intensity": .7}), ("drop_shadow", {})]).project
        import cv2

        def render(name):
            target = self.root / f"paused-{name}.png"
            engine.render_frame(project, 733, target, height=self.HEIGHT, overwrite=True)
            return cv2.imread(str(target), cv2.IMREAD_UNCHANGED)
        before, after = self.both_orders(render)
        self.assertTrue(np.array_equal(before, after))

    def test_clocked_effects_keyframes_highlights_and_reveals_keep_the_old_graph(self):
        cases = {
            "fade": self.editor([("glow", {}), ("fade", {"in_ms": 300})]).project,
            "grain": self.editor([("grain", {"amount": .3})]).project,
            "shake": self.editor([("shake", {"amount": .2})]).project,
        }
        keyframed = self.editor([("transform", {})])
        title = next(clip for clip in keyframed.project.clips if keyframed.project.source(clip.source_id).media_type == "Graphic")
        keyframed.set_keyframe(title.id, title.effects[0].id, "scale", 0, 1.0)
        keyframed.set_keyframe(title.id, title.effects[0].id, "scale", 2000, 1.3)
        cases["keyframed"] = keyframed.project
        reveal = self.editor([("glow", {})])
        reveal.project.sources[-1].graphic.reveal_cps = 12
        cases["reveal"] = reveal.project
        highlight = self.editor([("drop_shadow", {})])
        spoken = highlight.project.sources[-1]
        spoken.graphic.highlight_color = "#ffd54a"
        # A render hands the graph the highlight raster beside the plain one; the words are overlaid in time.
        paths = {spoken.id: str(self.root / "plain.png"), f"{spoken.id}:highlight": str(self.root / "highlight.png")}
        cases["highlight"] = (highlight.project, paths)
        for name, case in cases.items():
            project, paths = case if isinstance(case, tuple) else (case, None)
            with self.subTest(case=name):
                engine.STILL_EFFECTS_ONCE = False
                expected = self.graph(project, source_paths=paths)
                engine.STILL_EFFECTS_ONCE = True
                self.assertEqual(self.graph(project, source_paths=paths), expected)
                self.assertNotIn("[still", expected)
                if name == "highlight":
                    self.assertIn("highlight.png", " ".join(engine._build_graph(
                        project, self.WIDTH, self.HEIGHT, include_audio=False, source_paths=paths)[0]))

    def test_a_mask_run_with_keyframes_is_not_taken_for_still(self):
        editor = self.editor([("mask", {"combine": "add"}), ("mask", {"x": .5})])
        title = next(clip for clip in editor.project.clips if editor.project.source(clip.source_id).media_type == "Graphic")
        editor.set_keyframe(title.id, title.effects[1].id, "x", 0, .5)
        editor.set_keyframe(title.id, title.effects[1].id, "x", 2000, .1)
        engine.STILL_EFFECTS_ONCE = False
        expected = self.graph(editor.project)
        engine.STILL_EFFECTS_ONCE = True
        self.assertEqual(self.graph(editor.project), expected)
        self.assertNotIn("[still", expected)


if __name__ == "__main__":
    unittest.main()
