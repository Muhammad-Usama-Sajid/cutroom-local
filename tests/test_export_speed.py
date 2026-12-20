"""Faster exports of the owner's 4K vertical clips (15 Nov 2026: a 21 s family clip took 47-70 s plain and 280-333 s
with the edit brain's titles and punch-ins). Each change keeps the very same pictures:

- A Transform that does not move, scale or turn (only its anchor set, its opacity keyed - the brain's title cards)
  is an alpha gain: the title is a sprite cut to its box (before, it kept the whole canvas and its Draw On ran on
  every pixel of every frame).
- A keyed Transform's warp is skipped on the frames where it is the identity map (a punch-in holds scale 1 between
  its pops): the warp then gives the same picture as no warp.
- A render part late in a clip with a keyed Transform (it cannot seek: the warp counts frames) drops the frames
  before the part right after the CFR step, and the warp's counter starts at the number dropped.
- Large H.264 / H.265 videos are decoded by the NVIDIA card when this PC's decode test passed (the same frames);
  a render that fails with it is rendered once more with the processor's decoder."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import fast_effects
import hardware
import media_engine as engine
import sprite_layers
from effects import Effect, Graphic
from project import Editor, Project


def decoded(path: Path, width: int, height: int) -> np.ndarray:
    ffmpeg, _ffprobe = engine.discover_tools()
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True, timeout=300).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(np.int16)


def make_clip(path: Path, size: str, seconds: float, pixel_format: str = "yuv444p", lossless: bool = True):
    ffmpeg, _ffprobe = engine.discover_tools()
    quality = ["-qp", "0"] if lossless else ["-crf", "30"]
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", *quality, "-pix_fmt", pixel_format, str(path)],
                   check=True, capture_output=True, timeout=180)


class ExportSpeedTests(unittest.TestCase):
    WIDTH, HEIGHT = 180, 320

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import self_test
        self_test._load_fonts()
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-export-speed-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "pattern.mp4"
        make_clip(cls.source, f"{cls.WIDTH}x{cls.HEIGHT}", 3)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        for patcher in (mock.patch.object(engine, "RASTER_CACHE_DIR", self.root / f"rasters-{self.id()[-24:]}"),
                        mock.patch.dict(hardware._decoders), mock.patch.dict(engine._SOURCE_DECODE)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def render(self, project, name, *, window=None, **switches):
        """Lossless frames of a fast render (Export Media's path) and its picture graph; ``switches`` patch
        module flags (name -> value) for this render."""
        graphs = []
        real = engine._build_graph

        def keep(*args, **kwargs):
            result = real(*args, **kwargs)
            if not kwargs.get("namespace") and kwargs.get("include_video", True):
                graphs.append(result)
            return result
        modules = {"IDENTITY_GATE": fast_effects, "ENABLED": sprite_layers}
        patches = [mock.patch.object(modules.get(key, engine), key, value) for key, value in switches.items()]
        target = self.root / f"{name}.nut"
        for patch in patches:
            patch.start()
        try:
            with mock.patch.object(engine, "_build_graph", keep):
                engine.render_project(project, target, overwrite=True, intermediate=True, fast=True,
                                      frame_window=window, sound=False)
        finally:
            for patch in patches:
                patch.stop()
        return decoded(target, project.width, project.height), graphs[-1]

    def punch_in(self, seconds=3):
        """The brain's punch-in: the video scales to 1.12 and back, holding scale 1 in between."""
        editor = Editor(Project.new("Punch-in"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        clip = editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, seconds * 1000)
        effect = editor.add_effect(clip, "transform")
        editor.update_effect(clip, effect, {"anchor_x": .62, "anchor_y": .4})
        for at, value, mode in ((0, 1.0, "ease_in_out"), (140, 1.12, "linear"), (600, 1.12, "hold"),
                                (601, 1.0, "linear"), (1500, 1.0, "ease_in_out"), (1640, 1.12, "linear"),
                                (2100, 1.0, "linear")):
            editor.set_keyframe(clip, effect, "scale", at, value, mode)
        return editor.project

    # ---- sprites for anchor-only Transforms -------------------------------------------------------------------
    def test_a_title_whose_transform_only_fades_is_a_sprite_with_the_same_pictures(self):
        editor = Editor(Project.new("Card"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 1000)
        title = editor.add_graphic(Graphic(kind="rectangle", text="", x=30, y=120, width=120, height=8,
                                           color="#ffd54a"), "v2", 0, 1000)
        draw = editor.add_effect(title, "draw_on")
        editor.set_keyframe(title, draw, "progress", 100, 0.0, "linear")
        editor.set_keyframe(title, draw, "progress", 700, 1.0, "linear")
        fade = editor.add_effect(title, "transform")
        editor.update_effect(title, fade, {"anchor_x": .4609, "anchor_y": .3088})
        editor.set_keyframe(title, fade, "opacity", 0, 0.0, "linear")
        editor.set_keyframe(title, fade, "opacity", 300, 1.0, "linear")
        project = editor.project
        clip = next(c for c in project.clips if project.source(c.source_id).media_type == "Graphic")
        box = sprite_layers.plan(clip.effects, 0, clip, project, self.WIDTH, self.HEIGHT,
                                 (30, 120, 150, 128, self.WIDTH, self.HEIGHT))
        self.assertIsNotNone(box, "Before: the moved anchor kept the whole canvas")
        whole, whole_graph = self.render(project, "card-whole", ENABLED=False)
        sprite, sprite_graph = self.render(project, "card-sprite")
        self.assertRegex(sprite_graph[1], r"\]crop=\d+:\d+:\d+:\d+,tpad=", "Cut to its box before it is cloned")
        self.assertNotRegex(whole_graph[1], r"\]crop=\d+:\d+:\d+:\d+,tpad=")
        self.assertEqual(whole.shape, sprite.shape)
        self.assertEqual(int(np.abs(whole - sprite).max()), 0, "The same pictures")
        self.assertGreater(int(np.abs(sprite[2] - sprite[25]).max()), 0, "The line draws on")

    def test_a_still_transform_with_a_moved_anchor_is_only_an_alpha_gain(self):
        values = {"x": 0.0, "y": 0.0, "scale": 1.0, "rotation": 0.0, "opacity": 0.5, "anchor_x": .8, "anchor_y": .2}
        self.assertTrue(fast_effects.still_identity(values))
        self.assertFalse(fast_effects.still_identity({**values, "scale": 1.01}))
        self.assertFalse(fast_effects.still_identity({**values, "rotation": 3.0}))
        self.assertEqual(fast_effects.static_geometry_filters(values, Project.new("p"), 180, 320), [],
                         "The whole-canvas chain has no geometry filter either")

    # ---- the warp skipped where it is the identity ------------------------------------------------------------
    def test_the_punch_in_warp_runs_only_on_the_frames_that_move(self):
        project = self.punch_in()
        clip = project.clips[0]
        effect = clip.effects[0]
        values = {**engine.EFFECT_SPECS["transform"]["defaults"], **effect.params}
        moving = fast_effects.moving_frames(effect, values, 0, project, 92)
        # The first pop and its hold (0-600 ms), the second pop (1500-2100 ms); a frame on a key's time is left to
        # FFmpeg's own comparison (it moves). Scale 1 between them and after the last key.
        self.assertEqual(moving, [(0, 18), (45, 63)])
        old, old_graph = self.render(project, "gate-old", IDENTITY_GATE=False)
        new, new_graph = self.render(project, "gate-new")
        self.assertNotIn("enable='between(n,", old_graph[1])
        self.assertEqual(new_graph[1].count("enable='between(n,"), 2, "The picture's warp and the alpha's")
        self.assertEqual(old.shape, new.shape)
        self.assertEqual(int(np.abs(old - new).max()), 0, "The same pictures")
        self.assertGreater(int(np.abs(new[2] - new[10]).max()), 0, "The pop moves")

    def test_a_transform_that_never_rests_keeps_the_warp_everywhere(self):
        project = self.punch_in()
        effect = project.clips[0].effects[0]
        values = {**engine.EFFECT_SPECS["transform"]["defaults"], **effect.params}
        self.assertIsNone(fast_effects.moving_frames(effect, {**values, "x": 5.0}, 0, project, 92), "Moved")
        with mock.patch.object(fast_effects, "IDENTITY_GATE_RANGES", 1):
            self.assertIsNone(fast_effects.moving_frames(effect, values, 0, project, 92), "Too many stretches")

    # ---- render parts drop the frames before them -------------------------------------------------------------
    def test_a_late_part_of_a_punch_in_drops_earlier_frames_with_the_same_pictures(self):
        project = self.punch_in()
        window = (48, 66)
        old, old_graph = self.render(project, "skip-old", window=window, COUNTED_SKIP=False)
        new, new_graph = self.render(project, "skip-new", window=window)
        whole, _graph = self.render(project, "skip-whole")
        self.assertNotIn("trim=start_frame=46,", old_graph[1])
        self.assertIn("fps=30,trim=start_frame=46,", new_graph[1], "Dropped right after the CFR step")
        self.assertIn("(in-1+46)", new_graph[1], "The warp's counter starts at the frames dropped")
        self.assertEqual(int(np.abs(old - new).max()), 0, "The same pictures")
        self.assertEqual(int(np.abs(whole[48:66] - new).max()), 0, "The frames of the whole render")

    def test_parts_do_not_drop_frames_of_clips_whose_effects_count_or_remember(self):
        project = self.punch_in()
        clip = project.clips[0]
        source = project.source(clip.source_id)
        with engine.fast_effects():
            self.assertEqual(engine._counted_skip(clip, source, (48, 66), project), 46)
            self.assertEqual(engine._counted_skip(clip, source, None, project), 0, "No window")
            grain = Effect("g", "grain", params={"amount": .3})
            with mock.patch.object(clip, "effects", [*clip.effects, grain]):
                self.assertEqual(engine._counted_skip(clip, source, (48, 66), project), 0, "Grain's noise")
            with mock.patch.object(clip, "speed", 2.0):
                self.assertEqual(engine._counted_skip(clip, source, (48, 66), project), 0, "Another speed")
        self.assertEqual(engine._counted_skip(clip, source, (48, 66), project), 0, "The exact path keeps its clock")

    # ---- the NVIDIA decoder ------------------------------------------------------------------------------------
    def large_source(self, pixel_format="yuv420p"):
        path = self.root / f"large-{pixel_format}.mp4"
        if not path.exists():
            make_clip(path, "2176x1224", 0.4, pixel_format, lossless=False)
        return engine.probe_media(path)

    def test_only_large_8_bit_h264_or_h265_videos_are_decoded_on_the_card(self):
        with mock.patch.object(hardware, "decode_test", return_value=True) as tested:
            self.assertIsNone(engine._hardware_decodable(engine.probe_media(self.source)), "1080p or smaller")
            tested.assert_not_called()
            self.assertEqual(engine._hardware_decodable(self.large_source()), "h264")
            self.assertIsNone(engine._hardware_decodable(self.large_source("yuv444p")), "Not 4:2:0")
            with mock.patch.object(engine, "HARDWARE_DECODE", False):
                self.assertIsNone(engine._hardware_decodable(self.large_source()))
        with mock.patch.object(hardware, "decode_test", return_value=False):
            self.assertIsNone(engine._hardware_decodable(self.large_source()), "The PC's test failed")

    def test_an_export_graph_asks_for_the_card_and_a_paused_frame_does_not(self):
        source = self.large_source()
        editor = Editor(Project.new("Large"))
        editor.set_sequence_settings(width=source.width, height=source.height, fps=30)
        editor.add_clip(editor.add_source(source), "v1", 0, 0, 300)
        with mock.patch.object(hardware, "decode_test", return_value=True):
            inputs, _graph = engine._build_graph(editor.project, 1088, 612, include_audio=False,
                                                 hardware_decode=True)
            self.assertIn("-hwaccel", inputs)
            self.assertLess(inputs.index("-hwaccel"), inputs.index("-i"))
            plain, _graph = engine._build_graph(editor.project, 1088, 612, include_audio=False)
            self.assertNotIn("-hwaccel", plain, "Paused frames and previews keep the processor's decoder")

    def test_the_card_decodes_the_same_frames(self):
        if not hardware.decode_test("h264"):
            self.skipTest("No NVIDIA decoder passed the decode test on this PC")
        source = self.large_source()
        editor = Editor(Project.new("Large"))
        editor.set_sequence_settings(width=source.width, height=source.height, fps=30)
        editor.add_clip(editor.add_source(source), "v1", 0, 0, 400)
        frames, inputs = {}, []
        real = engine._build_graph

        def keep(*args, **kwargs):
            result = real(*args, **kwargs)
            inputs.extend(result[0])
            return result
        for decode in (False, True):
            target = self.root / f"decode-{decode}.nut"
            with mock.patch.object(engine, "HARDWARE_DECODE", decode), \
                    mock.patch.object(hardware, "card_busy", return_value=False), \
                    mock.patch.object(engine, "_build_graph", keep):
                engine.render_project(editor.project, target, overwrite=True, intermediate=True, fast=True,
                                      sound=False, width=1088)
            frames[decode] = decoded(target, 1088, 612)
            self.assertEqual("-hwaccel" in inputs, decode)
        self.assertEqual(frames[False].shape, frames[True].shape)
        self.assertEqual(int(np.abs(frames[False] - frames[True]).max()), 0)

    def test_a_render_that_fails_with_the_card_is_rendered_again_with_the_processor(self):
        calls = []

        def render(project, output, **options):
            calls.append(dict(options))
            if options.get("hardware_decode") is not None:
                options["hardware_decode"].append(True)
                raise engine.MediaError("NVDEC ran out of memory")
            return Path(output)
        wanted = mock.patch.object(engine, "_card_decode_wanted", return_value=True)
        wanted.start()
        self.addCleanup(wanted.stop)
        with mock.patch.object(engine, "_render_project", render):
            self.assertEqual(engine.render_project(object(), "x.mp4", fast=False), Path("x.mp4"))
        self.assertEqual(len(calls), 2)
        self.assertNotIn("hardware_decode", calls[1], "Once more without the card")
        calls.clear()

        def cancelled(project, output, **options):
            calls.append(options)
            options["hardware_decode"].append(True)
            raise engine.RenderCancelled("Operation cancelled.")
        with mock.patch.object(engine, "_render_project", cancelled), self.assertRaises(engine.RenderCancelled):
            engine.render_project(object(), "x.mp4")
        self.assertEqual(len(calls), 1, "A cancel is not rendered again")

    def test_a_busy_card_leaves_the_decoding_to_the_processor(self):
        def smi(use):
            return mock.patch.object(hardware.proc_guard, "run", return_value=subprocess.CompletedProcess(
                [], 0, f"{use}\n", ""))
        with smi(85):
            self.assertTrue(hardware.card_busy(), "Another program's model runs on the card")
        with smi(10):
            self.assertFalse(hardware.card_busy())
        with mock.patch.object(hardware.proc_guard, "run", side_effect=OSError("no nvidia-smi")):
            self.assertFalse(hardware.card_busy(), "No NVIDIA card: nothing to wait for")
        source = self.large_source()
        editor = Editor(Project.new("Large"))
        editor.set_sequence_settings(width=source.width, height=source.height, fps=30)
        editor.add_clip(editor.add_source(source), "v1", 0, 0, 300)
        with mock.patch.object(hardware, "decode_test", return_value=True):
            for busy in (True, False):
                with mock.patch.object(hardware, "card_busy", return_value=busy):
                    self.assertEqual(engine._card_decode_wanted(editor.project), not busy)
            with mock.patch.object(hardware, "card_busy", return_value=False):
                small = Editor(Project.new("Small"))
                small.add_clip(small.add_source(engine.probe_media(self.source)), "v1", 0, 0, 300)
                self.assertFalse(engine._card_decode_wanted(small.project), "Nothing large to decode")

    # ---- parts cut by their work -------------------------------------------------------------------------------
    def test_export_parts_are_cut_where_the_work_is(self):
        """The family clip's last second held two title cards: cut by length, that part ran alone long after the
        others. Parts are now cut by cost (a card frame costs several plain frames), on the same grain."""
        editor = Editor(Project.new("Cards"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 3000)
        project = editor.project
        costs = [1.0] * 360
        costs[300:] = [5.0] * 60  # The last two seconds hold a card.
        with mock.patch.object(engine, "_frame_costs", lambda _project, a, b: costs[a:b]):
            windows = engine._balanced_windows(project, [(0, 360)], 30, 6)
        self.assertEqual(windows[0][0], 0)
        self.assertEqual(windows[-1][1], 360)
        self.assertTrue(all(a < b and a % 30 == 0 for a, b in windows), windows)
        self.assertTrue(all(b1 == a2 for (_a1, b1), (a2, _b2) in zip(windows, windows[1:])), "No gap, no overlap")
        lengths = {b - a for a, b in windows if b <= 300}
        self.assertLess(max(b - a for a, b in windows if a >= 300), min(lengths), "Shorter parts where cards are")
        self.assertEqual(engine._frame_costs(project, 0, 90), [1.0] * 90, "A plain video: every frame costs 1")

    # ---- priority ----------------------------------------------------------------------------------------------
    def test_an_export_the_owner_waits_for_runs_at_normal_priority(self):
        """Measured 15 Nov 2026 on a busy processor: below normal, FFmpeg took 19-25 s for what took 3.5-4.3 s at
        normal priority. Export Media's render (foreground) runs at normal priority, its parts side by side too;
        previews and preparation stay below normal."""
        seen = []

        def run(command, duration_ms, error_path, cancel_event, progress, background=False, feed=None):
            seen.append(background)
            Path(command[-1]).write_bytes(b"x")  # The render's (temporary) output.
        editor = Editor(Project.new("Priority"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 500)
        with mock.patch.object(engine, "_run_render_locked", run):
            for foreground in (False, True):
                seen.clear()
                engine.render_project(editor.project, self.root / f"priority-{foreground}.mp4", overwrite=True,
                                      sound=False, foreground=foreground)
                self.assertEqual(seen, [not foreground], "Below normal only when nobody waits for it")
            seen.clear()
            jobs = [(["ffmpeg", str(self.root / f"part-{n}.mp4")], 100, self.root / f"part-{n}.log", 3)
                    for n in range(2)]
            engine._FOREGROUND.on = True
            try:
                engine._run_parts_side_by_side(jobs, 2, None, None, 6)
            finally:
                engine._FOREGROUND.on = False
            self.assertEqual(seen, [False, False], "Parts side by side take the export's priority")

    def test_export_media_asks_for_normal_priority(self):
        import main_window
        calls = []

        def render(snapshot, destination, **options):
            calls.append(options)
            return Path(destination)
        policy = mock.Mock()
        policy.check_file.return_value = mock.Mock(status="ok")
        editor = Editor(Project.new("Export"))
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 500)
        with mock.patch.object(main_window, "render_project", render):
            work, _sound = main_window.export_work(editor.project, self.root / "export.mp4", {}, overwrite=True,
                                                   content_policy=policy)
            work(None, None)
        self.assertTrue(calls[0]["foreground"])

    def test_the_decode_test_answers_no_for_other_codecs(self):
        self.assertFalse(hardware.decode_test("prores"))


if __name__ == "__main__":
    unittest.main()
