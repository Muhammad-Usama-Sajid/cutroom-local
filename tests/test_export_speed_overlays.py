"""Motion overlays in Export (EXPORTFAST, 16 Nov 2026; motion_overlay.ExportOverlays):

- every motion overlay track is its own stream at ITS place in the track order (helper PRESETS found that all of
  them were drawn at the highest overlay track's place: a stage on a low track covered the captions above it);
- the overlays are drawn at the export's size (decision 66 a), not at the sequence's size and shrunk by FFmpeg -
  within the paused-frame-against-export tolerance.

Every video is made by the test (FFmpeg's colour source); temporary folders only."""

from __future__ import annotations

import multiprocessing
import subprocess
import threading
import unittest
from unittest import mock

import numpy as np

from effects import Graphic
import media_engine
import motion_overlay
from tests.test_motion_overlay import FPS, H, W, MotionOverlayCase, box_plan, decode, is_red


def plan_box(x, y, width, height, colour, duration_ms=1000) -> dict:
    return {"width": W, "height": H, "fps": FPS, "duration_ms": duration_ms, "layers": [
        {"id": "box", "kind": "shape", "shape": "rect", "width": width, "height": height, "fill": colour,
         "anchor": [0, 0], "duration_ms": duration_ms, "transform": {"x": x, "y": y}}]}


def is_blue(pixel) -> bool:
    return pixel[2] > 200 and pixel[0] < 70 and pixel[1] < 70


def is_green(pixel) -> bool:
    return pixel[1] > 200 and pixel[0] < 70 and pixel[2] < 70


def decode_at(path, width, height) -> np.ndarray:
    ffmpeg = media_engine.discover_tools()[0]
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3)


class TrackPlaceTests(MotionOverlayCase):
    def layered(self):
        """A red overlay on a low track, a blue rectangle (a caption) above it, a green overlay on top."""
        self.add_box(500, 1000, track="v2", plan=plan_box(40, 40, 80, 40, "#FF0000"))
        middle = self.editor.add_track("Video")
        self.editor.add_graphic(Graphic(kind="rectangle", text="", x=60, y=50, width=40, height=20,
                                        color="#0000ff"), middle, 500, 1000, name="Caption")
        top = self.editor.add_track("Video")
        self.add_box(500, 1000, track=top, plan=plan_box(90, 55, 20, 10, "#00FF00"))

    def check(self, frame):
        self.assertTrue(is_blue(frame[52, 62]), "The caption covers the low overlay (before: the red was on top)")
        self.assertTrue(is_green(frame[60, 100]), "The top overlay covers the caption")
        self.assertTrue(is_red(frame[45, 45]), "The low overlay covers the footage")

    def test_each_overlay_track_is_drawn_at_its_own_place(self):
        self.layered()
        graphs = []
        real = media_engine._build_graph

        def keep(*args, **kwargs):
            result = real(*args, **kwargs)
            graphs.append(result)
            return result
        with mock.patch.object(media_engine, "_build_graph", keep):
            frames = decode(self.export())
        inputs, graph = graphs[-1]
        self.assertEqual(sum(value == "pipe:0" for value in inputs), 1, "The first stream on standard input")
        self.assertEqual(sum(value.startswith("\\\\.\\pipe\\cutroom-overlay-") for value in inputs), 1,
                         "The second on a named pipe")
        self.assertIn("[motionoverlay1]", graph)
        self.check(frames[10])
        self.assertFalse(is_red(frames[2][45, 45]), "Nothing before the clips")
        self.assertEqual(multiprocessing.active_children(), [], "Every drawing process ended")
        with mock.patch.object(motion_overlay, "TRACK_STREAMS", False):
            old = decode(self.export())[10]
        self.assertTrue(is_red(old[52, 62]), "Before: the low overlay was drawn above the caption")

    def test_parts_side_by_side_draw_each_track_at_its_place(self):
        self.layered()
        with mock.patch.object(media_engine, "PARALLEL_MIN_FRAMES", 4), \
                mock.patch.object(media_engine, "PART_SPLIT_MIN_FRAMES", 4), \
                mock.patch.object(media_engine, "part_workers", lambda count: min(2, count)), \
                mock.patch.object(media_engine, "_window_grain", lambda project: 5):
            frames = decode(self.export())
        self.check(frames[10])
        self.assertEqual([is_red(frame[45, 45]) for frame in frames], [5 <= n < 15 for n in range(20)])

    def test_cancel_stops_every_stream(self):
        self.layered()
        cancel = threading.Event()
        with self.assertRaises(media_engine.RenderCancelled):
            media_engine.render_project(self.editor.project, self.work / "cancelled.mp4", cancel_event=cancel,
                                        progress=lambda value: cancel.set())
        self.assertFalse((self.work / "cancelled.mp4").exists())
        self.assertEqual(multiprocessing.active_children(), [])

    def test_an_unused_pipe_is_released(self):
        self.layered()
        overlays, _piped = motion_overlay.export_overlay(self.editor.project, (0, 20), (W, H))
        self.assertEqual(len(overlays.hook), 2)
        pipe = overlays.pipes[1]
        overlays.close()
        self.assertEqual(pipe.state, "closed")


class ExportSizeTests(MotionOverlayCase):
    def test_overlays_are_drawn_at_the_export_size_within_the_preview_tolerance(self):
        import self_test
        self.add_box(500, 1000, plan=box_plan(1000))
        overlays, _piped = motion_overlay.export_overlay(self.editor.project, (0, 20), (W // 2, H // 2))
        self.assertEqual((overlays.plan["width"], overlays.plan["height"]), (W // 2, H // 2))
        self.assertIn(f"{W // 2}x{H // 2}", overlays.hook["arguments"], "Piped at the export's size")
        self.assertNotIn("scale=", overlays.hook["chain"], "Not shrunk by FFmpeg")
        new = decode_at(self.export(width=W // 2), W // 2, H // 2)
        with mock.patch.object(motion_overlay, "DRAW_AT_EXPORT_SIZE", False):
            old_overlays, _piped = motion_overlay.export_overlay(self.editor.project, (0, 20), (W // 2, H // 2))
            self.assertIn("scale=", old_overlays.hook["chain"], "Before: drawn big and shrunk")
            old = decode_at(self.export(width=W // 2), W // 2, H // 2)
        self.assertEqual(old.shape, new.shape)
        worst = max(self_test._block_difference(a[:, :, ::-1].copy(), b[:, :, ::-1].copy()) for a, b in zip(old, new))
        self.assertLessEqual(worst, self_test.PREVIEW_TOLERANCE)
        self.assertTrue(is_red(new[10][30, 40]), "The box, at half its place")

    def test_a_size_change_by_two_factors_keeps_the_old_way(self):
        self.add_box(500, 1000, plan=box_plan(1000))
        overlays, _piped = motion_overlay.export_overlay(self.editor.project, (0, 20), (W // 2, H))
        self.assertEqual((overlays.plan["width"], overlays.plan["height"]), (W, H))
        self.assertIn("scale=", overlays.hook["chain"])

    def test_drawn_at_scales_places_and_sizes_by_one_factor(self):
        compiled = {"width": 100, "height": 50, "fps": [10, 1], "duration_ms": 100, "_compiled": True, "layers": [
            {"anchor": [5.0, 2.0], "transform": {"x": [(0, 40.0, "linear", None), (50, 60.0, "hold", None)]}}]}
        half = motion_overlay.drawn_at(compiled, (50, 25))
        layer = half["layers"][0]["transform"]
        self.assertEqual((half["width"], half["height"]), (50, 25))
        self.assertEqual(layer["x"], [(0, 20.0, "linear", None), (50, 30.0, "hold", None)])
        self.assertEqual(layer["y"], [(0, 1.0, "hold", None)], "The anchor's own place, halved")
        self.assertEqual(layer["scale"], [(0, 0.5, "hold", None)])
        self.assertEqual(compiled["layers"][0]["transform"]["x"][0][1], 40.0, "The original plan is unchanged")
        self.assertIs(motion_overlay.drawn_at(compiled, (100, 50)), compiled)


if __name__ == "__main__":
    unittest.main()
