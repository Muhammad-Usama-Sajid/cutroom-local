"""The fast motion-overlay engine (overlay_renderer.py; ThorVG through thorvg-python): plan validation in plain
words, keyframe easing, pixels of a short render (a shape at a known place and colour, in real drawing processes),
Urdu words right to left, frame order across processes, cancel and the time limit, a Lottie colour slot, a glow,
draw-on, the screen blend of a light sprite, a failing process, and the overlay put on a video by FFmpeg.

Every Lottie and picture here is made by the test itself (no downloaded samples, no network)."""

import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

import easing
import fonts
import overlay_renderer as ov

RED = "#FF0000"


def square_lottie(colour=(1, 0, 0, 1)) -> dict:
    """A 100 x 100 Lottie: one square filling it, its colour in the slot "fill"."""
    return {"v": "5.7.0", "fr": 30, "ip": 0, "op": 30, "w": 100, "h": 100, "nm": "square", "ddd": 0, "assets": [],
            "slots": {"fill": {"p": {"a": 0, "k": list(colour)}}},
            "layers": [{"ddd": 0, "ind": 1, "ty": 4, "nm": "sq", "sr": 1, "ao": 0, "ip": 0, "op": 30, "st": 0,
                        "ks": {"o": {"a": 0, "k": 100}, "r": {"a": 0, "k": 0}, "p": {"a": 0, "k": [50, 50, 0]},
                               "a": {"a": 0, "k": [0, 0, 0]}, "s": {"a": 0, "k": [100, 100, 100]}},
                        "shapes": [{"ty": "gr", "it": [
                            {"ty": "rc", "d": 1, "s": {"a": 0, "k": [100, 100]}, "p": {"a": 0, "k": [0, 0]},
                             "r": {"a": 0, "k": 0}},
                            {"ty": "fl", "c": {"a": 0, "k": list(colour), "sid": "fill"}, "o": {"a": 0, "k": 100},
                             "r": 1},
                            {"ty": "tr", "p": {"a": 0, "k": [0, 0]}, "a": {"a": 0, "k": [0, 0]},
                             "s": {"a": 0, "k": [100, 100]}, "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100}}]}]}]}


def moving_box_plan(frames=10, fps=10, size=(160, 120)) -> dict:
    """A 20 x 10 red box whose left edge moves 10 pixels a frame from x = 10 (y 30..40)."""
    return {"width": size[0], "height": size[1], "fps": fps, "duration_ms": frames * 1000 // fps, "layers": [
        {"id": "box", "kind": "shape", "shape": "rect", "width": 20, "height": 10, "fill": RED, "anchor": [0, 0],
         "duration_ms": frames * 1000 // fps,
         "transform": {"x": [{"t": 0, "v": 10}, {"t": 1000 // fps, "v": 20, "ease": "linear"},
                             {"t": 1000 * frames // fps, "v": 10 + 10 * frames}], "y": 30}}]}


def collect(plan, **options):
    frames = []
    w, h = plan["width"], plan["height"]
    report = ov.stream_frames(plan, lambda i, v: frames.append((i, np.frombuffer(v, np.uint8).reshape(h, w, 4)
                                                                .copy())), **options)
    return report, frames


def left_edge(frame, row=35):
    xs = np.nonzero(frame[row, :, 3] > 128)[0]
    return int(xs.min()) if len(xs) else None


class OverlayTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fonts_before = fonts.state()
        cls.folder = tempfile.TemporaryDirectory(prefix="cutroom-overlay-")
        cls.root = Path(cls.folder.name)

    @classmethod
    def tearDownClass(cls):
        ov.clear_frame_cache()
        cls.folder.cleanup()
        fonts.restore(cls.fonts_before)

    def tearDown(self):
        ov.clear_frame_cache()

    def write_lottie(self, name="square.json", **kw) -> str:
        path = self.root / name
        path.write_text(json.dumps(square_lottie(**kw)), encoding="utf-8")
        return str(path)


class PlanTests(OverlayTestCase):
    def test_a_good_plan_is_filled_in(self):
        plan = ov.validate_plan(moving_box_plan())
        layer = plan["layers"][0]
        self.assertEqual(plan["fps"], [10, 1])
        self.assertEqual(layer["blend"], "normal")
        self.assertEqual(layer["box"], [0.0, 0.0, 20.0, 10.0])
        self.assertEqual(layer["transform"]["y"], [(0, 30.0, "hold", None)])
        self.assertEqual(ov.frame_count(plan), 10)

    def test_wrong_plans_say_what_is_wrong(self):
        lottie = self.write_lottie()
        good = {"width": 64, "height": 64, "fps": 30, "duration_ms": 1000}
        cases = [
            ({**good, "width": 63, "layers": []}, "even"),
            ({**good, "layers": [{"kind": "video", "duration_ms": 10}]}, "kind must be one of"),
            ({**good, "layers": [{"kind": "shape", "shape": "rect", "width": 5, "height": 5, "fill": "red",
                                  "duration_ms": 10}]}, "#RRGGBB"),
            ({**good, "layers": [{"kind": "shape", "shape": "rect", "width": 5, "height": 5, "blend": "screen",
                                  "duration_ms": 10}]}, "light sprites"),
            ({**good, "layers": [{"kind": "lottie", "file": lottie, "slots": {"colour": RED}, "duration_ms": 10}]},
             "no slot 'colour'"),
            ({**good, "layers": [{"id": "a", "kind": "shape", "shape": "ellipse", "width": 5, "height": 5,
                                  "duration_ms": 10}, {"id": "a", "kind": "shape", "shape": "ellipse", "width": 5,
                                                       "height": 5, "duration_ms": 10}]}, "no other layer"),
            ({**good, "layers": [{"kind": "shape", "shape": "rect", "width": 5, "height": 5, "duration_ms": 10,
                                  "transform": {"x": [{"t": 0, "v": 0, "ease": "Wobbly"}, {"t": 5, "v": 1}]}}]},
             "Unknown easing preset"),
            ({**good, "layers": [{"kind": "shape", "shape": "path", "path": [["L", 0, 0]], "duration_ms": 10}]},
             "must start with"),
            ({**good, "layers": [{"kind": "lottie", "file": str(self.root / "missing.json"), "duration_ms": 10}]},
             "exists"),
            ({**good, "layers": [{"kind": "text", "text": "  ", "duration_ms": 10}]}, "words"),
        ]
        for plan, words in cases:
            with self.subTest(words=words):
                with self.assertRaises(ov.OverlayPlanError) as caught:
                    ov.validate_plan(plan)
                self.assertIn(words, str(caught.exception))

    def test_keyframes_follow_cutroom_easing(self):
        keys = ov._keys([{"t": 0, "v": 0, "ease": "Enter"}, {"t": 1000, "v": 100}], "x")
        self.assertEqual(keys[0][2], "cubic")
        self.assertEqual(keys[0][3], easing.preset_curve("Enter"))
        self.assertAlmostEqual(ov.sample(keys, 400), 100 * easing.progress(0.4, easing.preset_curve("Enter")))
        self.assertEqual(ov.sample(keys, -5), 0)
        self.assertEqual(ov.sample(keys, 5000), 100)
        hold = ov._keys([[0, 1.0, "hold"], [100, 5.0]], "x")  # easing.preset_keys' tuple form
        self.assertEqual(ov.sample(hold, 99), 1.0)
        smooth = ov._keys([{"t": 0, "v": 0, "ease": "ease_in_out"}, {"t": 100, "v": 1}], "x")
        self.assertAlmostEqual(ov.sample(smooth, 25), 0.25 * 0.25 * (3 - 0.5))

    def test_text_slot_keeps_the_file_document(self):
        slots = {"title": {"p": {"k": [{"s": {"t": "old", "f": "Font", "s": 40}, "t": 0}]}}}
        made = json.loads(ov.lottie_slot_json({"title": {"text": "نیا"}}, slots, "Layer"))
        self.assertEqual(made["title"]["p"]["k"][0]["s"], {"t": "نیا", "f": "Font", "s": 40})
        self.assertEqual(slots["title"]["p"]["k"][0]["s"]["t"], "old")  # the file's own slot is not changed


class PixelTests(OverlayTestCase):
    def test_ten_frames_in_processes_put_the_box_in_place(self):
        report, frames = collect(moving_box_plan(), workers=2, chunk=2)
        self.assertEqual(report["frames"], 10)
        self.assertEqual(report["workers"], 2)
        self.assertEqual([index for index, _ in frames], list(range(10)))
        for index, frame in frames:
            with self.subTest(frame=index):
                self.assertEqual(left_edge(frame), 10 + 10 * index)
                x = 10 + 10 * index + 10
                self.assertEqual(frame[35, x].tolist(), [255, 0, 0, 255])   # straight alpha, R G B A
                self.assertEqual(frame[45, x].tolist()[3], 0)               # below the box: transparent
                self.assertEqual(int(frame[:, :, 3].astype(bool).sum()), 200)  # exactly 20 x 10 pixels

    def test_paused_frame_matches_the_stream(self):
        plan = moving_box_plan()
        _, frames = collect(plan, workers=0)
        still = ov.render_frame(plan, 450)   # 450 ms at 10 fps is frame 4
        np.testing.assert_array_equal(still, frames[4][1])

    def test_frames_stay_in_order_across_processes(self):
        plan = moving_box_plan(frames=23, fps=20, size=(320, 64))
        # Three processes, ranges of two frames, two slots each (the smallest ring): order and pictures hold.
        report, frames = collect(plan, workers=3, chunk=2, memory_mb=0)
        self.assertEqual([index for index, _ in frames], list(range(23)))
        self.assertEqual([left_edge(frame) for _, frame in frames], [10 + 10 * i for i in range(23)])
        self.assertEqual(report["workers"], 3)

    def test_lottie_colour_slot_size_and_place(self):
        lottie = self.write_lottie()
        plan = {"width": 200, "height": 100, "fps": 30, "duration_ms": 100, "layers": [
            {"kind": "lottie", "file": lottie, "size": [40, 40], "slots": {"fill": "#0000FF"}, "duration_ms": 100,
             "transform": {"x": 150, "y": 50}}]}
        frame = ov.render_frame(plan, 0)
        self.assertEqual(frame[50, 150].tolist(), [0, 0, 255, 255])
        ys, xs = np.nonzero(frame[:, :, 3] > 128)
        self.assertEqual((xs.min(), xs.max(), ys.min(), ys.max()), (130, 169, 30, 69))

    def test_glow_lights_pixels_around_the_shape(self):
        plan = {"width": 120, "height": 120, "fps": 30, "duration_ms": 100, "layers": [
            {"kind": "shape", "shape": "rect", "width": 40, "height": 40, "fill": "#FFFFFF", "duration_ms": 100,
             "transform": {"x": 60, "y": 60}, "glow": {"color": "#FFD23C", "radius": 6}}]}
        frame = ov.render_frame(plan, 0)
        self.assertEqual(frame[60, 60].tolist(), [255, 255, 255, 255])
        outside = frame[60, 84]                    # 4 pixels right of the box's edge
        self.assertGreater(int(outside[3]), 20)
        self.assertLess(int(outside[3]), 255)
        for got, want in zip(outside[:3].tolist(), (255, 210, 60)):
            self.assertAlmostEqual(got, want, delta=3)        # the glow's colour (straight alpha)
        self.assertEqual(int(frame[2, 2, 3]), 0)   # far away: nothing

    def test_draw_on_shows_part_of_the_outline(self):
        plan = {"width": 120, "height": 40, "fps": 30, "duration_ms": 100, "layers": [
            {"kind": "shape", "shape": "path", "path": [["M", 10, 20], ["L", 110, 20]], "fill": None,
             "stroke": {"color": "#00FF00", "width": 6, "cap": "butt"}, "duration_ms": 100,
             "transform": {"draw": 0.5}}]}
        frame = ov.render_frame(plan, 0)
        xs = np.nonzero(frame[20, :, 3] > 128)[0]
        self.assertEqual((int(xs.min()), int(xs.max())), (10, 59))

    def test_screen_sprite_turns_brightness_into_light(self):
        image = QImage(4, 1, QImage.Format.Format_RGB32)
        for x, value in enumerate((0, 64, 128, 255)):
            image.setPixelColor(x, 0, QColor(value, value, value))
        path = self.root / "light.png"
        self.assertTrue(image.save(str(path)))
        layer = {"kind": "sprite", "file": str(path), "blend": "screen", "duration_ms": 100}
        compiled = ov.compile_plan({"width": 16, "height": 16, "duration_ms": 100, "layers": [layer]})
        pixels = np.frombuffer(compiled["layers"][0]["pixels"], np.uint8).reshape(1, 4, 4)
        self.assertEqual(pixels[0, :, 3].tolist(), [0, 64, 128, 255])          # alpha = brightness
        self.assertEqual(pixels[0, 1:, :3].tolist(), [[255] * 3] * 3)        # the light itself is white
        normal = ov.compile_plan({"width": 16, "height": 16, "duration_ms": 100,
                                  "layers": [{**layer, "blend": "normal"}]})
        self.assertEqual(np.frombuffer(normal["layers"][0]["pixels"], np.uint8)[3::4].tolist(), [255] * 4)

    def test_yuva420p_planes_use_hd_colours(self):
        rgba = np.zeros((8, 8, 4), np.uint8)
        rgba[2:6, 2:6] = (255, 0, 0, 255)          # an opaque red square
        rgba[0:2, 6:8] = (255, 255, 255, 128)      # a half-transparent white corner
        out = np.empty(8 * 8 * 5 // 2, np.uint8)
        ov.rgba_to_yuva420p(rgba, out)
        y, u, v, a = out[:64].reshape(8, 8), out[64:80].reshape(4, 4), out[80:96].reshape(4, 4), out[96:].reshape(8, 8)
        self.assertEqual(int(y[3, 3]), 63)         # BT.709 limited range red: Y 63, U 102, V 240
        self.assertEqual((int(u[1, 1]), int(v[1, 1])), (102, 240))
        self.assertEqual(int(a[3, 3]), 255)
        self.assertEqual((int(y[0, 7]), int(a[0, 7])), (235, 128))  # white keeps its colour, alpha stays as drawn
        self.assertEqual((int(u[0, 3]), int(v[0, 3])), (128, 128))
        self.assertEqual((int(y[7, 0]), int(a[7, 0]), int(u[3, 0]), int(v[3, 0])), (16, 0, 128, 128))  # nothing

    def test_processes_send_yuva420p_frames(self):
        plan = moving_box_plan()
        _, rgba_frames = collect(plan, workers=0)
        frames = []
        report = ov.stream_frames(plan, lambda i, v: frames.append(np.frombuffer(v, np.uint8).copy()), workers=2,
                                  pixel_format="yuva420p")
        self.assertEqual(report["frames"], 10)
        expected = np.empty(160 * 120 * 5 // 2, np.uint8)
        for index, frame in enumerate(frames):
            ov.rgba_to_yuva420p(rgba_frames[index][1], expected)
            np.testing.assert_array_equal(frame, expected)
        with self.assertRaises(ov.OverlayError):
            ov.stream_frames(plan, lambda i, v: None, workers=0, pixel_format="nv12")

    def test_layers_outside_their_time_are_not_drawn(self):
        plan = moving_box_plan()
        plan["layers"][0].update(start_ms=300, duration_ms=200)
        self.assertEqual(int(ov.render_frame(plan, 200)[:, :, 3].sum()), 0)
        self.assertGreater(int(ov.render_frame(plan, 300)[:, :, 3].sum()), 0)
        self.assertEqual(int(ov.render_frame(plan, 500)[:, :, 3].sum()), 0)


class UrduTextTests(OverlayTestCase):
    def shaped(self, text, font):
        plan = {"width": 800, "height": 200, "fps": 30, "duration_ms": 100, "layers": [
            {"kind": "text", "text": text, "font": font, "font_size": 48, "duration_ms": 100,
             "transform": {"x": 400, "y": 100}}]}
        return plan, ov.compile_plan(plan)["layers"][0]

    def test_urdu_words_run_right_to_left(self):
        plan, layer = self.shaped("اللہ کے نام سے", fonts.URDU_FONT)
        words = layer["words"]
        self.assertTrue(layer["rtl"])
        self.assertEqual([w["word"] for w in words], ["اللہ", "کے", "نام", "سے"])
        starts = [w["x0"] for w in words]
        self.assertEqual(starts, sorted(starts, reverse=True))  # the first word is the rightmost
        for left, right in zip(words[1:], words):
            self.assertLessEqual(left["x1"], right["x0"] + 1)
        # Ink where Qt put each word: the drawn frame has pixels inside every word's x range.
        frame = ov.render_frame(plan, 0)
        offset = 400 - layer["box"][2] / 2
        for word in words:
            a, b = int(offset + word["x0"]) + 2, int(offset + word["x1"]) - 2
            with self.subTest(word=word["word"]):
                self.assertGreater(int(frame[:, a:b, 3].astype(bool).sum()), 30)

    def test_english_words_run_left_to_right(self):
        _, layer = self.shaped("one two three", fonts.ENGLISH_FONT)
        starts = [w["x0"] for w in layer["words"]]
        self.assertFalse(layer["rtl"])
        self.assertEqual(starts, sorted(starts))


class ProcessControlTests(OverlayTestCase):
    def test_cancel_stops_every_process(self):
        cancel = threading.Event()
        seen = []

        def progress(done, total):
            seen.append(done)
            cancel.set()

        with self.assertRaises(ov.OverlayCancelled):
            collect(moving_box_plan(frames=200, fps=10), workers=2, chunk=1, cancel=cancel, progress=progress)
        self.assertTrue(seen)
        self.assertLess(seen[-1], 200)
        self.assertEqual(multiprocessing.active_children(), [])

    def test_time_limit_stops_the_render(self):
        with self.assertRaises(ov.OverlayError) as caught:
            collect(moving_box_plan(frames=50), workers=0, time_limit_s=0)
        self.assertIn("longer than its limit", str(caught.exception))
        self.assertNotIsInstance(caught.exception, ov.OverlayCancelled)

    def test_a_failing_process_is_reported(self):
        lottie = self.write_lottie("gone.json")
        plan = {"width": 64, "height": 64, "fps": 10, "duration_ms": 1000, "layers": [
            {"kind": "lottie", "file": lottie, "duration_ms": 1000}]}
        compiled = ov.compile_plan(plan)
        os.remove(lottie)
        with self.assertRaises(ov.OverlayError) as caught:
            collect(compiled, workers=2, time_limit_s=60)
        self.assertIn("could not open the Lottie file", str(caught.exception))
        self.assertEqual(multiprocessing.active_children(), [])


class OverVideoTests(OverlayTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import media_engine
        cls.ffmpeg = media_engine.discover_tools()[0]
        cls.video = cls.root / "grey.mp4"
        subprocess.run([cls.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=0x808080:s=160x120:r=10:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(cls.video)], check=True)

    def frame_rgb(self, path, index):
        raw = subprocess.run([self.ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path), "-vf",
                              f"select=eq(n\\,{index})", "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24",
                              "-"], check=True, capture_output=True).stdout
        return np.frombuffer(raw, np.uint8).reshape(120, 160, 3)

    def test_overlay_goes_on_the_video(self):
        for pixel_format in ov.PIXEL_FORMATS:
            with self.subTest(pixel_format=pixel_format):
                output = self.root / f"out-{pixel_format}.mp4"
                report = ov.render_over_video(moving_box_plan(), self.video, output, encoder="libx264", workers=2,
                                              ffmpeg=self.ffmpeg, pixel_format=pixel_format)
                self.assertTrue(output.is_file())
                self.assertFalse((self.root / f"out-{pixel_format}.part.mp4").exists())
                self.assertEqual(report["encoder"], "libx264")
                self.assertEqual(report["frames"], 10)
                frame = self.frame_rgb(output, 3)
                red = frame[34:37, 43:47].reshape(-1, 3).mean(axis=0)   # inside the box of frame 3 (x 40..59)
                self.assertGreater(red[0], 200)
                self.assertLess(red[1], 60)
                grey = frame[80, 80]                                   # the video where nothing is drawn
                self.assertTrue(all(110 < int(v) < 150 for v in grey), grey)

    def test_cancel_leaves_no_file(self):
        output = self.root / "cancelled.mp4"
        cancel = threading.Event()
        with self.assertRaises(ov.OverlayCancelled):
            ov.render_over_video(moving_box_plan(frames=100), self.video, output, encoder="libx264", workers=1,
                                 cancel=cancel, progress=lambda done, total: cancel.set(), ffmpeg=self.ffmpeg)
        self.assertFalse(output.exists())
        self.assertFalse((self.root / "cancelled.part.mp4").exists())
        self.assertEqual(multiprocessing.active_children(), [])

    def test_command_reads_the_overlay_from_the_pipe(self):
        compiled = ov.compile_plan(moving_box_plan())
        command = ov.overlay_command("ffmpeg", "in.mp4", "out.mp4", compiled, ov.encoder_args("libx264"))
        self.assertIn("pipe:0", command)
        self.assertEqual(command[command.index("-pix_fmt") + 1], "rgba")
        graph = command[command.index("-filter_complex") + 1]
        self.assertIn("overlay=format=auto", graph)
        self.assertIn("scale=160:120", graph)
        yuva = ov.overlay_command("ffmpeg", "in.mp4", "out.mp4", compiled, [], "yuva420p")
        self.assertEqual(yuva[yuva.index("-pix_fmt") + 1], "yuva420p")
        self.assertIn("overlay=format=yuv420", yuva[yuva.index("-filter_complex") + 1])
        self.assertEqual(ov.choose_encoder(160, 120, "libx264"), "libx264")


if __name__ == "__main__":
    unittest.main()
