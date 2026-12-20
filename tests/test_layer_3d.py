"""3D Transform: a layer turned in depth is a perspective warp of its corners.

The corner formula is checked against rotation matrices; rendered frames are checked
against the predicted quadrilateral (inside opaque, outside transparent); keyframed
rotation plays through the same formula per frame (paused frames at several times
equal the static prediction and the export); a flat, unmoved layer adds no filter."""

import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from effects import EFFECT_SPECS, Keyframe
import media_engine as engine
from project import Editor, Project

W, H, FPS = 160, 90, 10


def reference_corners(values, width, height):
    """The same projection with explicit rotation matrices (numpy-free, plain lists)."""
    a, b, c = (math.radians(values[name]) for name in ("rotation_x", "rotation_y", "rotation_z"))
    # Rotations about X (top edge away: negative y goes to positive z), Y (right edge away) and Z
    # (clockwise on screen, y pointing down), applied in that order to the flat card (z = 0).
    rx = [[1, 0, 0], [0, math.cos(a), math.sin(a)], [0, -math.sin(a), math.cos(a)]]
    ry = [[math.cos(b), 0, -math.sin(b)], [0, 1, 0], [math.sin(b), 0, math.cos(b)]]
    rz = [[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]]

    def apply(matrix, vector):
        return [sum(matrix[row][k] * vector[k] for k in range(3)) for row in range(3)]
    ax, ay = values["anchor_x"] * width, values["anchor_y"] * height
    focal = (width / 2) / math.tan(math.radians(values["field_of_view"]) / 2)
    out = []
    for cx, cy in ((0, 0), (width, 0), (0, height), (width, height)):
        # World: origin at the canvas centre, the card's anchor at depth position_z; the camera
        # sits focal px in front of the canvas, looking along +z (the z = 0 plane at 1:1).
        local = apply(rz, apply(ry, apply(rx, [cx - ax, cy - ay, 0.0])))
        world = [ax - width / 2 + local[0], ay - height / 2 + local[1], local[2] + values["position_z"]]
        scale = focal / max(focal + world[2], focal * 0.05)
        out.append((width / 2 + world[0] * scale, height / 2 + world[1] * scale))
    return out


def inside(quad, x, y):
    """Point in the convex quadrilateral tl, tr, br, bl (any winding)."""
    tl, tr, bl, br = quad
    polygon = [tl, tr, br, bl]
    signs = []
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        signs.append((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1) > 0)
    return all(signs) or not any(signs)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class Layer3DTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-layer3d-")
        cls.root = Path(cls.directory.name)
        cls.media = cls.root / "white.mov"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=white:s={W}x{H}:r={FPS}:d=2",
                        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv444p", str(cls.media)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, params=None, keyframes=None):
        project = Project.new()
        project.width, project.height, project.fps = W, H, FPS
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.media))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        effect_id = editor.add_effect(clip_id, "transform_3d")
        if params:
            editor.update_effect(clip_id, effect_id, params)
        if keyframes:
            clip = editor.project.clip(clip_id)
            effect = next(e for e in clip.effects if e.id == effect_id)
            for name, keys in keyframes.items():
                effect.keyframes[name] = [Keyframe(time_ms, value) for time_ms, value in keys]
            editor.project.validate()
        return editor, clip_id

    def alpha(self, path):
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGBA8888)
        return lambda x, y: image.pixelColor(int(x), int(y)).alpha()

    def check_quad(self, path, quad, label):
        alpha = self.alpha(path)
        checked_in = checked_out = 0
        for y in range(2, H - 2, 4):
            for x in range(2, W - 2, 4):
                # Skip points within 2 px of an edge (anti-aliased border).
                near = any(inside(quad, x + dx, y + dy) != inside(quad, x, y) for dx in (-2, 2) for dy in (-2, 2))
                if near:
                    continue
                if inside(quad, x, y):
                    self.assertGreater(alpha(x, y), 230, f"{label}: ({x}, {y}) inside the card")
                    checked_in += 1
                else:
                    self.assertLess(alpha(x, y), 25, f"{label}: ({x}, {y}) outside the card")
                    checked_out += 1
        self.assertGreater(checked_in, 20, label)
        self.assertGreater(checked_out, 20, label)

    def test_corner_formula_matches_rotation_matrices(self):
        defaults = EFFECT_SPECS["transform_3d"]["defaults"]
        for values in ({**defaults, "rotation_y": 35.0}, {**defaults, "rotation_x": -50.0, "position_z": 120.0},
                       {**defaults, "rotation_x": 20, "rotation_y": -30, "rotation_z": 15, "position_z": -30,
                        "anchor_x": 0.3, "anchor_y": 0.7, "field_of_view": 70}):
            for got, expected in zip(engine.layer_3d_corners(values, W, H), reference_corners(values, W, H)):
                self.assertAlmostEqual(got[0], expected[0], places=6)
                self.assertAlmostEqual(got[1], expected[1], places=6)
        flat = engine.layer_3d_corners(defaults, W, H)
        self.assertEqual([tuple(round(v, 9) for v in p) for p in flat], [(0, 0), (W, 0), (0, H), (W, H)])
        turned = engine.layer_3d_corners({**defaults, "rotation_y": 40.0}, W, H)
        self.assertLess(turned[1][1], 0 + 1e-9 + 30, "Right edge recedes: shorter")
        self.assertGreater(abs(turned[3][1] - turned[1][1]), 0)
        self.assertLess(turned[3][1] - turned[1][1], turned[2][1] - turned[0][1], "The receding edge is shorter")
        tilted = engine.layer_3d_corners({**defaults, "rotation_x": 40.0}, W, H)
        self.assertLess(tilted[1][0] - tilted[0][0], tilted[3][0] - tilted[2][0], "Top edge away: narrower than bottom")
        # Pushed back with the anchor at a corner: it shrinks toward the canvas centre (the camera's
        # axis), as in After Effects, not toward its anchor.
        pushed = engine.layer_3d_corners({**defaults, "anchor_x": 0.0, "anchor_y": 0.0, "position_z": 200.0}, W, H)
        self.assertGreater(pushed[0][0], 0.5)
        self.assertGreater(pushed[0][1], 0.5)
        self.assertAlmostEqual((pushed[0][0] + pushed[3][0]) / 2, W / 2, places=6)

    def test_rendered_card_matches_the_prediction_and_identity_adds_nothing(self):
        for params in ({"rotation_y": 40.0}, {"rotation_x": 35.0, "rotation_z": 10.0}, {"position_z": 150.0},
                       {"rotation_y": 30.0, "anchor_x": 0.0, "field_of_view": 80.0}):  # Hinged on the left edge.
            editor, _clip = self.project(params)
            values = {**EFFECT_SPECS["transform_3d"]["defaults"], **params}
            frame = engine.render_frame(editor.project, 500, self.root / "card.png", overwrite=True, transparent=True)
            self.check_quad(frame, engine.layer_3d_corners(values, W, H), str(params))
        editor, _clip = self.project({"anchor_x": 0.2, "field_of_view": 90.0})
        self.assertNotIn("perspective", engine._build_graph(editor.project, W, H)[1], "Flat card in place: no warp")

    def test_keyframed_rotation_plays_through_the_same_formula(self):
        editor, _clip = self.project(keyframes={"rotation_y": [(0, 0.0), (1000, 60.0)], "position_z": [(0, 0.0), (1000, 80.0)]})
        defaults = EFFECT_SPECS["transform_3d"]["defaults"]
        graph = engine._build_graph(editor.project, W, H)[1]
        self.assertIn("eval=frame", graph)
        with engine.fast_effects():
            self.assertEqual(engine._build_graph(editor.project, W, H)[1], graph, "Live playback uses the same warp")
        movie = engine.render_project(editor.project, self.root / "turn.mov", video_codec="prores4444")
        for position in (300, 500, 800):
            fraction = position / 1000
            values = {**defaults, "rotation_y": 60.0 * fraction, "position_z": 80.0 * fraction}
            quad = engine.layer_3d_corners(values, W, H)
            paused = engine.render_frame(editor.project, position, self.root / f"turn-{position}.png", overwrite=True,
                                         transparent=True)
            self.check_quad(paused, quad, f"paused {position}")
            still = self.root / f"turn-movie-{position}.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf",
                            f"select=eq(n\\,{position // 100})", "-frames:v", "1", "-pix_fmt", "rgba", str(still)],
                           check=True, capture_output=True, timeout=60, **engine._process_options())
            self.check_quad(still, quad, f"export {position}")

    def test_cubic_keyframes_on_depth_anchor_and_lens_render_the_eased_card(self):
        """A cubic (Bezier) keyframe's solve in the warp expression used easing.expression's scratch
        registers 2-6, which the warp had its own values in (found 2026-11-06: cubic keys on
        position_z, anchor_x or field_of_view rendered a wrong card, 2476 of 3090 sample points
        off); the paused frame and the export must show the card at the eased value."""
        import easing
        curve = [0.9, 0.0, 0.1, 1.0]  # A hard ease in / out: at 30 % of the way the value is 6 % along.
        defaults = EFFECT_SPECS["transform_3d"]["defaults"]
        unit = 0.3
        fraction = easing.progress(unit, curve)
        self.assertLess(fraction, 0.07)
        for name, low, high, static, export in (("position_z", 0.0, 300.0, {"rotation_y": 30.0}, True),
                                                ("anchor_x", 0.0, 1.0, {"rotation_y": 40.0}, False),
                                                ("field_of_view", 30.0, 90.0, {"rotation_y": 30.0, "position_z": 60.0}, False)):
            editor, clip_id = self.project(static)
            effect = editor.project.clip(clip_id).effects[0]
            effect.keyframes[name] = [Keyframe(0, low, "cubic", list(curve)), Keyframe(1000, high)]
            editor.project.validate()
            values = {**defaults, **static, name: low + (high - low) * fraction}
            quad = engine.layer_3d_corners(values, W, H)
            paused = engine.render_frame(editor.project, int(unit * 1000), self.root / f"cubic-{name}.png", overwrite=True,
                                         transparent=True)
            self.check_quad(paused, quad, f"paused cubic {name}")
            if export:
                movie = engine.render_project(editor.project, self.root / "cubic.mov", video_codec="prores4444")
                still = self.root / "cubic-movie.png"
                subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf",
                                f"select=eq(n\\,{int(unit * FPS)})", "-frames:v", "1", "-pix_fmt", "rgba", str(still)],
                               check=True, capture_output=True, timeout=60, **engine._process_options())
                self.check_quad(still, quad, f"export cubic {name}")

    def test_windowed_renders_of_animated_warps_match_the_full_render(self):
        """Range previews, In / Out exports and long-export parts render windows; an animated
        warp's clock counts frames from the chain's first frame, so such clips must not be seeked
        to the window (found 2026-11-06: frames differed by a mean of 66-80 before the fix). With
        the live stand-ins (a fast export, Export Media's default) a keyframed Transform and a
        Shake are such warps too (same day: means of 66-96 and 19-74 before their fix)."""
        import contextlib
        pattern = self.root / "pattern.mov"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={W}x{H}:r={FPS}:d=4",
                        "-c:v", "libx264", "-qp", "0", "-g", "5", "-pix_fmt", "yuv444p", str(pattern)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

        def frames(path):
            out = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-f", "rawvideo",
                                  "-pix_fmt", "rgb24", "pipe:1"], check=True, capture_output=True, timeout=60,
                                 **engine._process_options()).stdout
            size = W * H * 3
            return [out[i:i + size] for i in range(0, len(out), size)]
        # (kind, keyframed parameter, keys, static parameters, fast stand-ins)
        cases = (("corner_pin", "x1", [(0, 1.0), (3000, 0.5)], None, False),
                 ("transform_3d", "rotation_y", [(0, 0.0), (3000, 60.0)], None, False),
                 ("transform", "scale", [(0, 1.0), (3000, 0.4)], None, True),
                 ("shake", None, None, {"amount": 20.0, "frequency": 1.0}, True))
        for kind, name, keys, params, fast in cases:
            project = Project.new()
            project.width, project.height, project.fps = W, H, FPS
            editor = Editor(project)
            source_id = editor.add_source(engine.probe_media(pattern))
            clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=4000)
            effect_id = editor.add_effect(clip_id, kind)
            effect = next(e for e in editor.project.clip(clip_id).effects if e.id == effect_id)
            if keys:
                effect.keyframes[name] = [Keyframe(t, v) for t, v in keys]
            if params:
                editor.update_effect(clip_id, effect_id, params)
            editor.project.validate()
            stand_ins = engine.fast_effects if fast else contextlib.nullcontext
            with stand_ins():
                self.assertEqual(engine._window_seeks(editor.project, 20), ({}, {}), f"{kind}: no seek into an animated warp")
            full = engine.render_project(editor.project, self.root / f"{kind}-full.nut", intermediate=True, fast=fast)
            part = engine.render_project(editor.project, self.root / f"{kind}-part.nut", intermediate=True,
                                         frame_window=(20, 30), fast=fast)
            self.assertEqual(frames(part), frames(full)[20:30], kind)
            if keys:
                effect.keyframes = {}
                editor.update_effect(clip_id, effect_id, {name: keys[-1][1]})
                with stand_ins():
                    self.assertTrue(engine._window_seeks(editor.project, 20)[0], f"{kind}: a static warp still seeks")
            else:
                self.assertTrue(engine._window_seeks(editor.project, 20)[0], f"{kind}: the exact filters read the clock")


if __name__ == "__main__":
    unittest.main()
