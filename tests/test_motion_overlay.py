"""Motion overlays on the timeline (motion_overlay.py; docs/OVERLAY.md section 6): the graphic kind and its check,
graphic.insert_motion_overlay's presets with the look's colours and the asset library, the refusal over a protected
part, one plan for Export with only the clips' frames piped into the same FFmpeg run at the overlay track's place
(also in parts side by side), cancel, a broken overlay failing the export, the paused frame through the graphic
raster path, and the credits of the assets an overlay draws.

Every video and asset is made by the test (FFmpeg's colour source, the library's two built-in test assets);
no network, temporary folders only. FFmpeg uses libx264 here (hardware.py tests NVENC)."""

from __future__ import annotations

from dataclasses import asdict
import multiprocessing
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from effects import Graphic, graphic_from_dict, validate_graphic
import media_engine
import motion_assets
import motion_look
import motion_overlay
import overlay_renderer
from project import Editor, Project

W, H, FPS = 160, 120, 10
GREY = 128


def box_plan(duration_ms=1000, colour="#FF0000") -> dict:
    """A 40 x 20 box at x 60..100, y 50..70 for the whole clip."""
    return {"width": W, "height": H, "fps": FPS, "duration_ms": duration_ms, "layers": [
        {"id": "box", "kind": "shape", "shape": "rect", "width": 40, "height": 20, "fill": colour,
         "anchor": [0, 0], "duration_ms": duration_ms, "transform": {"x": 60, "y": 50}}]}


def decode(path: Path) -> np.ndarray:
    ffmpeg = media_engine.discover_tools()[0]
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3)


def is_red(pixel) -> bool:
    return pixel[0] > 200 and pixel[1] < 70 and pixel[2] < 70


def is_grey(pixel) -> bool:
    return all(abs(int(value) - GREY) <= 12 for value in pixel)


class MotionOverlayCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        motion_overlay.attach(Editor)
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-motion-overlay-"))
        cls.video = cls.folder / "grey.mp4"
        ffmpeg = media_engine.discover_tools()[0]
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"color=c=0x808080:s={W}x{H}:r={FPS}:d=3", "-f", "lavfi", "-i",
                        "anullsrc=r=48000:cl=stereo", "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", str(cls.video)], check=True)
        cls.probed = media_engine.probe_media(cls.video)

    @classmethod
    def tearDownClass(cls):
        overlay_renderer.clear_frame_cache()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="case-", dir=self.folder))
        self.editor = Editor(Project.new("Overlay"))
        self.editor.set_sequence_settings(width=W, height=H, fps=FPS)
        self.editor.motion_asset_library = motion_assets.fixture_library(self.work / "data")
        source = self.editor.add_source(self.probed)
        self.video_clip = self.editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=2000)

    def tearDown(self):
        overlay_renderer.clear_frame_cache()

    def add_box(self, start_ms=500, duration_ms=1000, track="v2", plan=None) -> str:
        graphic = Graphic(kind="motion_overlay", text="", x=0, y=0, width=W, height=H,
                          overlay=plan or box_plan(duration_ms))
        return self.editor.add_graphic(graphic, track, start_ms, duration_ms, name="Box")

    def export(self, **options) -> Path:
        out = self.work / f"out-{len(list(self.work.glob('out-*')))}.mp4"
        media_engine.render_project(self.editor.project, out, **options)
        return out


class GraphicKindTests(MotionOverlayCase):
    def test_the_kind_is_checked_and_saved_with_its_plan(self):
        graphic = Graphic(kind="motion_overlay", text="", width=W, height=H, overlay=box_plan())
        validate_graphic(graphic)
        loaded = graphic_from_dict(asdict(graphic))
        self.assertEqual(loaded.overlay, box_plan())
        self.add_box()
        again = Project.from_dict(self.editor.project.to_dict())
        overlay = next(s for s in again.sources if s.graphic is not None and s.graphic.kind == "motion_overlay")
        self.assertEqual(overlay.graphic.overlay, box_plan())
        broken = box_plan()
        broken["layers"][0]["kind"] = "hologram"
        with self.assertRaisesRegex(ValueError, "motion overlay is not valid"):
            validate_graphic(Graphic(kind="motion_overlay", text="", overlay=broken))
        with self.assertRaisesRegex(ValueError, "Only a motion overlay"):
            validate_graphic(Graphic(kind="text", text="Title", overlay=box_plan()))

    def test_a_missing_asset_file_does_not_stop_a_project_loading(self):
        plan = box_plan()
        plan["layers"].append({"id": "gone", "kind": "lottie", "file": str(self.work / "gone.json"),
                               "duration_ms": 500})
        validate_graphic(Graphic(kind="motion_overlay", text="", overlay=plan))
        with self.assertRaises(overlay_renderer.OverlayPlanError):
            overlay_renderer.validate_plan(plan)


class CommandTests(MotionOverlayCase):
    def test_icon_glow_on_a_new_top_track_with_the_looks_colours_in_one_undo(self):
        before = self.editor.project.to_dict()
        placed = self.editor.insert_motion_overlay("icon_glow", start_ms=200, duration_ms=2500,
                                                   asset_id="cutroom:test-star")
        project = self.editor.project
        track = project.track(placed["track_id"])
        self.assertEqual(track.name, motion_overlay.TRACK_NAME)
        self.assertEqual(project.tracks.index(track), max(i for i, t in enumerate(project.tracks)
                                                          if t.kind == "Video"), "On top of the video tracks")
        clip = project.clip(placed["clip_id"])
        self.assertEqual((clip.start_ms, clip.duration_ms), (200, 2500))
        plan = project.source(clip.source_id).graphic.overlay
        look = motion_look.look(motion_look.DEFAULT_LOOK)
        halo, icon = plan["layers"]
        self.assertEqual((halo["kind"], icon["kind"]), ("svg", "svg"))
        self.assertEqual(halo["glow"]["color"], look.palette["ring"])
        self.assertEqual(icon["color"], look.palette["text"])
        self.assertGreater(len(halo["transform"]["opacity"]), 4, "The glow breathes")
        frame = overlay_renderer.render_frame(plan, 1000)
        self.assertGreater(int((frame[:, :, 3] > 0).sum()), 50, "The icon is drawn")
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_every_preset_makes_a_valid_plan_and_overlaps_go_on_a_second_track(self):
        first = self.editor.insert_motion_overlay("light_sweep", start_ms=0, duration_ms=1000)
        second = self.editor.insert_motion_overlay("asset", start_ms=500, duration_ms=1000,
                                                   asset_id="cutroom:test-glow-dot")
        third = self.editor.insert_motion_overlay("text_pop", start_ms=1200, duration_ms=800, text="Sabr")
        names = [self.editor.project.track(item["track_id"]).name for item in (first, second, third)]
        self.assertEqual(names, [motion_overlay.TRACK_NAME, f"{motion_overlay.TRACK_NAME} 2",
                                 motion_overlay.TRACK_NAME])
        for item in (first, second, third):
            plan = self.editor.project.source(item["source_id"]).graphic.overlay
            overlay_renderer.validate_plan(plan)
        words = self.editor.project.source(third["source_id"]).graphic.overlay["layers"][0]
        self.assertEqual(words["text"], "SABR", "The headline role is in capitals")
        urdu = motion_overlay.build_plan("text_pop", W, H, FPS, 1000, text="صبر")
        self.assertIn("stroke", urdu["layers"][0], "Nastaliq gets a stroke to be read on footage")

    def test_a_named_track_busy_at_that_time_gives_way_to_a_free_one(self):
        # Proof run 4 (2 Dec 2026): the self-check's replacement piece named a track that already held a clip there
        # and was refused ("Clips cannot overlap"); a 7 s stretch stayed empty.
        first = self.editor.insert_motion_overlay("light_sweep", start_ms=0, duration_ms=1000)
        busy = first["track_id"]
        later = self.editor.insert_motion_overlay("text_pop", start_ms=1500, duration_ms=800, text="Sabr",
                                                  track_id=busy)
        self.assertEqual(later["track_id"], busy, "a named track free at that time is used")
        moved = self.editor.insert_motion_overlay("text_pop", start_ms=500, duration_ms=800, text="Shukr",
                                                  track_id=busy)
        self.assertNotEqual(moved["track_id"], busy)
        self.assertTrue(self.editor.project.track(moved["track_id"]).name.startswith(motion_overlay.TRACK_NAME))

    def test_a_black_line_lottie_is_shown_in_the_looks_colour(self):
        black = self.work / "black-dot.json"
        black.write_text(motion_assets.TEST_FILES["cutroom:test-glow-dot"].decode().replace(
            '"k":[1,0.85,0.3,1]', '"k":[0,0,0,1]'), encoding="utf-8")
        asset = {"path": str(black), "format": "lottie", "id": "own:black", "flags": [],
                 "colour_slots": {"line": "currentColor"}}
        plan = motion_overlay.build_plan("asset", W, H, FPS, 1000, asset=asset)
        look = motion_look.look(motion_look.DEFAULT_LOOK)
        self.assertEqual(plan["layers"][0]["recolor"], {"#000000": look.palette["text"]})
        frame = overlay_renderer.render_frame(plan, 600)
        solid = frame[frame[:, :, 3] == 255]
        self.assertGreater(len(solid), 20)
        self.assertTrue((solid[:, :3] > 240).all(), "The black dot is drawn white")
        self.assertIn('"k":[0,0,0,1]', black.read_text(encoding="utf-8"), "The file itself is unchanged")

    def test_wrong_requests_say_why(self):
        for args, words in (({"preset": "fireworks"}, "preset"), ({"preset": "icon_glow"}, "asset_id"),
                            ({"preset": "text_pop"}, "words"), ({"preset": "light_sweep", "duration_ms": 50},
                                                                "duration_ms"),
                            ({"preset": "asset", "asset_id": "cutroom:nothing"}, "no motion asset")):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, words):
                self.editor.insert_motion_overlay(**args)

    def test_a_protected_part_is_never_covered(self):
        self.editor.set_source_protected_ranges(self.editor.project.clip(self.video_clip).source_id, [[800, 1400]])
        before = self.editor.project.to_dict()
        with self.assertRaisesRegex(ValueError, "protected part"):
            self.editor.insert_motion_overlay("light_sweep", start_ms=1000, duration_ms=1000)
        self.assertEqual(self.editor.project.to_dict(), before)
        self.editor.insert_motion_overlay("light_sweep", start_ms=1500, duration_ms=400)


class TimelineMathTests(MotionOverlayCase):
    def test_runs_of_frames_and_their_timestamps(self):
        first, second = self.add_box(500, 300), self.add_box(1500, 200)
        a, b = self.editor.project.clip(first), self.editor.project.clip(second)
        runs = motion_overlay.frame_runs(self.editor.project, [a, b], (0, 20))
        self.assertEqual(runs, [(5, 9), (15, 18)], "Each run ends with one empty frame")
        expression = motion_overlay.pts_expression(runs)
        stamps = [eval(expression.replace("\\,", ",").replace("N", str(n)), {"gte": lambda x, y: int(x >= y)})
                  for n in range(7)]
        self.assertEqual(stamps, [5, 6, 7, 8, 15, 16, 17])
        self.assertEqual(motion_overlay.frame_runs(self.editor.project, [a, b], (6, 16)), [(6, 9), (15, 16)])

    def test_a_trimmed_clip_keeps_its_own_clock(self):
        plan = box_plan(1000)
        plan["layers"][0]["transform"]["x"] = [{"t": 0, "v": 0}, {"t": 1000, "v": 100}]
        clip_id = self.add_box(0, 1000, plan=plan)
        clip = self.editor.project.clip(clip_id)
        clip.in_ms, clip.duration_ms = 300, 700  # The clip shows its graphic from 300 ms, at the timeline's 0.
        merged = motion_overlay.merged_plan(self.editor.project, [clip])
        self.assertEqual((merged["layers"][0]["start_ms"], merged["layers"][0]["skip_ms"]), (0, 300))
        for at in (0, 200, 600):
            np.testing.assert_array_equal(overlay_renderer.render_frame(merged, at),
                                          overlay_renderer.render_frame(plan, at + 300))
        self.assertFalse(overlay_renderer.render_frame(merged, 800)[:, :, 3].any(), "Nothing after the clip")


class ExportTests(MotionOverlayCase):
    def test_the_overlay_is_piped_into_the_export_and_only_its_frames_are_drawn(self):
        self.add_box(500, 1000)
        spy = mock.patch.object(overlay_renderer, "stream_frames", wraps=overlay_renderer.stream_frames)
        raster = mock.patch("graphics_renderer.draw_motion_overlay", side_effect=AssertionError("rastered"))
        with spy as streamed, raster:
            frames = decode(self.export())
        self.assertEqual(len(frames), 20)
        self.assertEqual(streamed.call_args.kwargs["indices"], list(range(5, 16)))
        for index in range(20):
            with self.subTest(frame=index):
                inside = 5 <= index < 15
                self.assertEqual(is_red(frames[index][60, 80]), inside)
                self.assertTrue(is_grey(frames[index][10, 10]), "The footage outside the box is untouched")
        self.assertEqual(multiprocessing.active_children(), [], "Every drawing process ended")

    def test_the_overlay_sits_at_its_tracks_place(self):
        self.add_box(500, 1000)
        top = self.editor.add_track("Video")
        self.editor.add_graphic(Graphic(kind="rectangle", text="", x=70, y=55, width=20, height=10,
                                        color="#0000ff"), top, 500, 1000, name="Blue")
        frame = decode(self.export())[10]
        self.assertGreater(int(frame[60, 80][2]), 200, "The blue layer above covers the overlay")
        self.assertTrue(is_red(frame[52, 62]), "The overlay covers the footage below")
        paused = self.work / "paused.png"
        media_engine.render_frame(self.editor.project, 1000, paused)
        image = QImage(str(paused))
        self.assertGreater(image.pixelColor(80, 60).blue(), 200)
        self.assertGreater(image.pixelColor(62, 52).red(), 200, "The paused frame draws the overlay too")

    def test_parts_side_by_side_each_pipe_their_own_frames(self):
        self.add_box(500, 1000)
        with mock.patch.object(media_engine, "PARALLEL_MIN_FRAMES", 4), \
                mock.patch.object(media_engine, "PART_SPLIT_MIN_FRAMES", 4), \
                mock.patch.object(media_engine, "part_workers", lambda count: min(2, count)), \
                mock.patch.object(media_engine, "_window_grain", lambda project: 5):
            frames = decode(self.export())
        self.assertEqual([is_red(frame[60, 80]) for frame in frames], [5 <= n < 15 for n in range(20)])

    def test_the_pipe_may_carry_yuva420p(self):
        self.add_box(500, 1000)
        with mock.patch.object(motion_overlay, "PIPE_PIXEL_FORMAT", "yuva420p"):
            frames = decode(self.export())
        self.assertEqual([is_red(frame[60, 80]) for frame in frames], [5 <= n < 15 for n in range(20)])
        self.assertTrue(is_grey(frames[10][10, 10]))

    def test_cancel_stops_ffmpeg_and_the_drawing_processes(self):
        self.add_box(0, 2000, plan=box_plan(2000))
        cancel = threading.Event()
        with self.assertRaises(media_engine.RenderCancelled):
            media_engine.render_project(self.editor.project, self.work / "cancelled.mp4", cancel_event=cancel,
                                        progress=lambda value: cancel.set())
        self.assertFalse((self.work / "cancelled.mp4").exists())
        self.assertEqual(multiprocessing.active_children(), [])

    def test_a_broken_overlay_fails_the_export_in_plain_words(self):
        plan = box_plan()
        lottie = self.work / "icon.json"
        lottie.write_text(motion_assets.TEST_FILES["cutroom:test-glow-dot"].decode(), encoding="utf-8")
        plan["layers"].append({"id": "icon", "kind": "lottie", "file": str(lottie), "duration_ms": 500})
        self.add_box(500, 1000, plan=plan)
        lottie.unlink()
        with self.assertRaisesRegex(media_engine.MediaError, "motion overlay"):
            self.export()

    def test_an_overlay_with_effects_takes_the_raster_path(self):
        clip_id = self.add_box(500, 1000)
        self.editor.add_effect(clip_id, "color")
        self.assertEqual(motion_overlay.pipe_clips(self.editor.project), [])
        with mock.patch.object(overlay_renderer, "stream_frames", side_effect=AssertionError("piped")):
            frames = decode(self.export())
        self.assertTrue(is_red(frames[10][60, 80]))


class CreditTests(MotionOverlayCase):
    def test_the_files_an_overlay_draws_are_credited(self):
        data = self.work / "core-data"
        library = motion_assets.MotionAssets(data, http=motion_assets.OfflineHttp())
        star = self.work / "star.svg"
        star.write_bytes(motion_assets.TEST_FILES["cutroom:test-star"])
        record = library.import_by_hand(star, "lordicon", credit="Star icon by Test Maker (Lordicon)")
        self.editor.motion_asset_library = library
        self.assertEqual(motion_overlay.credit_lines(self.editor.project, data), [])
        self.editor.insert_motion_overlay("icon_glow", start_ms=0, duration_ms=1000, asset_id=record["id"])
        self.assertEqual(motion_overlay.overlay_files(self.editor.project), [record["path"]])
        self.assertEqual(motion_overlay.credit_lines(self.editor.project, data),
                         ["Star icon by Test Maker (Lordicon)"])


if __name__ == "__main__":
    unittest.main()
