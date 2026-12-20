"""Exports in bounded memory (the owner's proof run, 20 Nov 2026: two of four real exports failed with FFmpeg's
"Cannot allocate memory").

Measured on his saved projects: each talk piece carried six punch-ins - six keyed Transforms - and the fast export
drew each as a full-frame perspective warp with a second warp for its alpha (about 85 MB of FFmpeg memory per
Transform at 1080 x 1920, scratchpad memfix/synth.py); a part of the export held 48 warps and one FFmpeg reached
3.7 GB, three parts side by side 7.8 GB, more than the PC had free. Now:

- adjacent keyed Transforms on the whole canvas are ONE warp (fast_effects.transform_runs /
  merged_geometry_filters): the same map, two perspective filters instead of two per Transform;
- the parts' memory estimate counts each warp (media_engine._input_memory), and the parts that run side by side
  are as many as the free memory holds (part_workers);
- a render that runs out of memory anyway is rendered once more, its parts one after another and shorter."""

import ctypes
import os
import re
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import command_catalog
import fast_effects
import hardware
import media_engine as engine
from project import Editor, Project

command_catalog.install_commands()  # captions.apply_style (caption_styles.attach).

# The proof's punch-ins (IMG_7233): scale 1 -> 1.2 at different moments, each Transform with its own anchor.
PUNCH_INS = (
    ((0.5401, 0.48), ((0, 1.0, "hold"), (300, 1.0, "ease_in_out"), (440, 1.2, "hold"), (900, 1.0, "hold"))),
    ((0.5404, 0.4491), ((1000, 1.0, "hold"), (1300, 1.2, "hold"), (1700, 1.0, "hold"))),
    ((0.5353, 0.5016), ((1800, 1.0, "hold"), (2100, 1.2, "hold"), (2400, 1.0, "hold"))),
    ((0.5433, 0.4498), ((2500, 1.0, "hold"), (2700, 1.2, "hold"), (3000, 1.0, "hold"))),
    ((0.5296, 0.4562), ((3100, 1.0, "hold"), (3300, 1.2, "hold"), (3500, 1.0, "hold"))),
    ((0.5181, 0.4932), ((3600, 1.0, "linear"), (3800, 1.25, "hold"), (4000, 1.0, "hold"))),
)


def decoded(path: Path, width: int, height: int) -> np.ndarray:
    ffmpeg, _ffprobe = engine.discover_tools()
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True, timeout=300).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(np.int16)


def make_clip(path: Path, size: str, seconds: float):
    ffmpeg, _ffprobe = engine.discover_tools()
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=30:d={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", str(path)],
                   check=True, capture_output=True, timeout=300)


def add_punch_ins(editor, clip, punch_ins=PUNCH_INS):
    for (anchor_x, anchor_y), keys in punch_ins:
        effect = editor.add_effect(clip, "transform")
        editor.update_effect(clip, effect, {"anchor_x": anchor_x, "anchor_y": anchor_y})
        for at, value, mode in keys:
            editor.set_keyframe(clip, effect, "scale", at, value, mode)


class _PeakMemory:
    """Records the peak memory (commit) of every FFmpeg a render starts (Windows; read from the process handle
    after it ended)."""

    def __init__(self):
        self.processes = []
        self.lock = threading.Lock()

    def popen(self, real):
        def started(*args, **kwargs):
            process = real(*args, **kwargs)
            with self.lock:
                self.processes.append(process)
            return process
        return started

    def peaks(self) -> list[int]:
        class Counters(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_uint32), ("PageFaultCount", ctypes.c_uint32),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        result = []
        for process in self.processes:
            counters = Counters(cb=ctypes.sizeof(Counters))
            handle = ctypes.c_void_p(int(process._handle))
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                result.append(int(counters.PeakPagefileUsage))
        return result


class _Renders(unittest.TestCase):
    WIDTH, HEIGHT = 180, 320

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import self_test
        self_test._load_fonts()
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-export-memory-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "pattern.mp4"
        make_clip(cls.source, f"{cls.WIDTH}x{cls.HEIGHT}", 5)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def setUp(self):
        for patcher in (mock.patch.object(engine, "RASTER_CACHE_DIR", self.root / f"rasters-{self.id()[-24:]}"),
                        mock.patch.dict(hardware._decoders), mock.patch.dict(engine._SOURCE_DECODE)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def render(self, project, name, *, merge=True, window=None):
        """Lossless frames of a fast render (Export Media's path) and its picture graphs."""
        graphs = []
        real = engine._build_graph

        def keep(*args, **kwargs):
            result = real(*args, **kwargs)
            if not kwargs.get("namespace") and kwargs.get("include_video", True):
                graphs.append(result[1])
            return result
        target = self.root / f"{name}.nut"
        with mock.patch.object(engine, "_build_graph", keep), \
                mock.patch.object(fast_effects, "MERGE_TRANSFORMS", merge):
            engine.render_project(project, target, overwrite=True, intermediate=True, fast=True,
                                  frame_window=window, sound=False)
        return decoded(target, project.width, project.height), graphs

    def talk(self, pieces=1, punch_ins=PUNCH_INS, seconds=4.2):
        editor = Editor(Project.new("Punch-ins"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        source = editor.add_source(engine.probe_media(self.source))
        length = int(seconds * 1000 / pieces)
        for number in range(pieces):
            clip = editor.add_clip(source, "v1", number * length, 0, length)
            add_punch_ins(editor, clip, punch_ins)
        return editor


class MergedPunchInTests(_Renders):
    def test_six_punch_ins_on_a_talk_piece_are_one_warp_the_same_picture_and_no_black_edge(self):
        project = self.talk().project
        old, old_graphs = self.render(project, "punch-old", merge=False)
        new, new_graphs = self.render(project, "punch-new")
        self.assertEqual(old_graphs[-1].count("perspective="), 12, "Before: two warps per Transform")
        self.assertEqual(new_graphs[-1].count("perspective="), 2, "One warp and its alpha for the six")
        self.assertEqual(old.shape, new.shape)
        # At most one punch-in is not the identity on any frame: the very same warp inside the picture.
        self.assertEqual(int(np.abs(old[:, 4:-4, 4:-4] - new[:, 4:-4, 4:-4]).max()), 0)
        # The edge, on the zoomed frames (about 60 of the 126): each later Transform's transparent ring (the
        # outside of its warp) cut the zoomed picture's outer pixels to black; one warp keeps the picture there.
        zoomed = [frame for frame in range(len(new)) if np.abs(old[frame] - new[frame]).max() > 0]
        self.assertGreaterEqual(len(zoomed), 40)
        for frame in zoomed:
            self.assertGreater(float(new[frame, 0].mean()), float(old[frame, 0].mean()) + 20, frame)

    def test_zooms_that_overlap_are_one_warp_of_both_maps(self):
        overlapping = (((0.4, 0.4), ((0, 1.0, "linear"), (1000, 1.3, "hold"))),
                       ((0.6, 0.55), ((500, 1.0, "linear"), (1500, 1.2, "hold"))))
        project = self.talk(punch_ins=overlapping, seconds=2).project
        old, _old_graphs = self.render(project, "overlap-old", merge=False)
        new, new_graphs = self.render(project, "overlap-new")
        self.assertEqual(new_graphs[-1].count("perspective="), 2)
        # The old graph resampled twice (a softer picture), the new one once: the same places, close pictures.
        difference = np.abs(old - new)
        self.assertLess(float(difference.mean()), 3.0)
        self.assertEqual(int(np.abs(old[0] - new[0]).max()), 0, "Frame 0: both are the identity")

    def test_only_zooms_that_never_bring_back_what_left_the_canvas_join_a_run(self):
        editor = self.talk(seconds=1)
        clip = editor.project.clips[0]
        effects = [effect for effect in clip.effects if effect.enabled]
        self.assertEqual(fast_effects.transform_runs(effects), {0: 6})

        def keyed(values, scale_keys, **keys):
            effect = editor.add_effect(clip.id, "transform")
            editor.update_effect(clip.id, effect, values)
            for at, value in scale_keys:
                editor.set_keyframe(clip.id, effect, "scale", at, value, "linear")
            for name, pairs in keys.items():
                for at, value in pairs:
                    editor.set_keyframe(clip.id, effect, name, at, value, "linear")
            return next(e for e in editor.project.clip(clip.id).effects if e.id == effect)

        first = keyed({"anchor_x": .5, "anchor_y": .5}, ((0, 1.0), (500, 1.2)))
        zoom_out = keyed({"anchor_x": .5, "anchor_y": .5}, ((0, 1.0), (500, 0.8)))
        moving = keyed({"anchor_x": .5, "anchor_y": .5}, ((0, 1.0), (500, 1.2)), x=((0, 0.0), (500, 40.0)))
        turning = keyed({"anchor_x": .5, "anchor_y": .5, "rotation": 10.0}, ((0, 1.0), (500, 1.2)))
        fading = keyed({"anchor_x": .5, "anchor_y": .5, "opacity": 0.5}, ((0, 1.0), (500, 1.2)))
        for later in (zoom_out, moving, turning):
            self.assertEqual(fast_effects.transform_runs([first, later]), {}, later.params)
        self.assertEqual(fast_effects.transform_runs([moving, first]), {0: 2}, "The first one may move")
        self.assertEqual(fast_effects.transform_runs([turning, first]), {0: 2}, "The first one may turn")
        self.assertEqual(fast_effects.transform_runs([first, fading, first]), {0: 2}, "Only the last may fade")
        self.assertEqual(fast_effects.transform_runs([fading, first]), {}, "A fade cannot come before a warp")
        with mock.patch.object(fast_effects, "MERGE_TRANSFORMS", False):
            self.assertEqual(fast_effects.transform_runs([first, first]), {})

    def test_a_late_render_part_keeps_the_merged_warp_on_the_whole_render_s_frames(self):
        project = self.talk().project
        whole, _graphs = self.render(project, "whole")
        late, _late_graphs = self.render(project, "late", window=(60, 120))
        self.assertEqual(int(np.abs(whole[60:120] - late).max()), 0, "A part's frames are the whole render's")


class MemoryBudgetTests(_Renders):
    def test_the_parts_estimate_counts_each_warp(self):
        project = self.talk().project
        clip, source = project.clips[0], project.source(project.clips[0].source_id)
        with engine.fast_effects():
            merged = engine._input_memory(project, clip, source, 1080, 1920)
            with mock.patch.object(fast_effects, "MERGE_TRANSFORMS", False):
                separate = engine._input_memory(project, clip, source, 1080, 1920)
        exact = engine._input_memory(project, clip, source, 1080, 1920)
        frame = 1080 * 1920 * 4
        self.assertEqual(separate - exact, 6 * engine.WARP_FRAMES * frame, "Six warps")
        self.assertEqual(merged - exact, engine.WARP_FRAMES * frame, "One warp")

    def test_parts_side_by_side_fit_the_free_memory(self):
        gigabyte = 1024**3
        with mock.patch.object(engine, "physical_memory_bytes", return_value=32 * gigabyte), \
                mock.patch.object(engine, "PART_MEMORY_BYTES", 3 * gigabyte), \
                mock.patch.object(os, "cpu_count", return_value=12):
            with mock.patch.object(engine, "available_memory_bytes", return_value=40 * gigabyte):
                self.assertEqual(engine.part_workers(10), 3)
            with mock.patch.object(engine, "available_memory_bytes", return_value=5 * gigabyte):
                self.assertEqual(engine.part_workers(10), 1, "The proof's PC had about 5 GB free")
            with mock.patch.object(engine, "available_memory_bytes", return_value=8 * gigabyte):
                self.assertEqual(engine.part_workers(10), 2)

    def test_a_render_out_of_memory_runs_once_more_one_part_at_a_time(self):
        project = self.talk(pieces=2, seconds=2).project
        calls = []
        real = engine._render_project

        def failing(*args, **kwargs):
            calls.append((getattr(engine._LOW_MEMORY, "on", False), engine.part_workers(10)))
            if len(calls) == 1:
                raise engine.MediaError("FFmpeg could not finish the render.\n[fc#0] Error while filtering: "
                                        "Cannot allocate memory")
            return real(*args, **kwargs)
        target = self.root / "retry.mp4"
        with mock.patch.object(engine, "_render_project", failing), \
                mock.patch.object(engine, "available_memory_bytes", return_value=64 * 1024**3), \
                mock.patch.object(engine, "physical_memory_bytes", return_value=32 * 1024**3), \
                mock.patch.object(engine, "PART_MEMORY_BYTES", 3 * 1024**3), \
                mock.patch.object(os, "cpu_count", return_value=12), \
                self.assertLogs("cutroom", "WARNING") as logged:
            engine.render_project(project, target, overwrite=True, fast=True)
        self.assertIn("ran out of memory", logged.output[0])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], (False, 3))
        self.assertEqual(calls[1], (True, 1), "Once more: one part at a time")
        self.assertTrue(target.is_file())
        self.assertFalse(getattr(engine._LOW_MEMORY, "on", False), "Switched back after the render")


class HighlightSpriteTests(_Renders):
    """A spoken-word caption (karaoke, active box...) was drawn on the whole canvas: a card that rises or pops in
    was a full-canvas warp (16 karaoke cards rising in: 2.7 GB in one FFmpeg, 20 Nov 2026). Now it is a sprite:
    cut to the box that holds its words, the words overlaid on the box, the rise / pop a moving resize. A card
    that does not move keeps the whole canvas (tests/test_word_highlight.py holds its graph)."""
    WIDTH, HEIGHT = 360, 640

    def captions(self, style, enter):
        from motion_templates import default_caption
        editor = Editor(Project.new("Spoken words"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 2000)
        words = [(0, 300, "This"), (300, 600, "is"), (600, 900, "the"), (900, 1300, "real"), (1300, 1900, "secret")]
        editor.insert_caption_template(default_caption(editor.project),
                                       [(0, 1900, "This is the real secret", words)])
        editor.apply_caption_style(style, options={"enter": enter})
        return editor.project

    def test_rising_and_popping_spoken_word_cards_are_sprites_with_the_same_pictures(self):
        import self_test
        import sprite_layers
        for style, enter in (("karaoke", "rise"), ("active_box", "pop")):
            with self.subTest(style=style):
                project = self.captions(style, enter)
                cards = [clip for clip in project.clips if project.source(clip.source_id).media_type == "Graphic"]
                self.assertTrue(cards)
                with mock.patch.object(sprite_layers, "ENABLED", False):
                    old, old_graphs = self.render(project, f"{style}-old")
                new, new_graphs = self.render(project, f"{style}-new")
                self.assertGreaterEqual(old_graphs[-1].count("perspective="), 2 * len(cards),
                                        "Before: a full-canvas warp per card")
                self.assertEqual(new_graphs[-1].count("perspective="), 0, "The rise / pop is a moving resize")
                cut = re.findall(r"crop=\d+:\d+:\d+:\d+,tpad=stop_mode=clone:stop_duration", new_graphs[-1])
                self.assertGreaterEqual(len(cut), 2 * len(cards), "Each card and its highlight cut to the box")
                self.assertEqual(old.shape, new.shape)
                worst = max(self_test._block_difference(a.astype(np.uint8)[:, :, ::-1], b.astype(np.uint8)[:, :, ::-1])
                            for a, b in zip(old, new))
                self.assertLessEqual(worst, self_test.PREVIEW_TOLERANCE, style)
                lit = [frame for frame in (5, 15, 25, 35) if int(np.abs(new[frame] - new[frame + 9]).max()) > 0]
                self.assertTrue(lit, "The spoken word moves along")


PART_BUDGET = 1024**3


@unittest.skipUnless(os.name == "nt", "FFmpeg's peak memory is read from its Windows process handle")
class ShortExportMemoryTests(unittest.TestCase):
    """A 30 s vertical Short at 1080 x 1920: ten talk pieces with the proof's six punch-ins each and 40 caption
    cards that rise in (the style Claude chose for IMG_7233: a keyed y on every card) exports with each FFmpeg in
    bounded memory. Before: twelve full-frame warps per piece."""
    PIECES, PIECE_MS = 10, 3000

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import self_test
        self_test._load_fonts()
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-short-memory-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "talk.mp4"
        make_clip(cls.source, "1080x1920", cls.PIECES * cls.PIECE_MS / 1000)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def short(self):
        from motion_templates import default_caption
        editor = Editor(Project.new("Short"))
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        source = editor.add_source(engine.probe_media(self.source))
        for number in range(self.PIECES):
            start = number * self.PIECE_MS
            clip = editor.add_clip(source, "v1", start, start, self.PIECE_MS)
            # Every Transform on every piece (as the edit leaves them after its cuts); the zooms fall where the
            # whole talk's punch-ins are.
            punch_ins = tuple((anchor, tuple((at + start * (number % 3 == 0), value, mode) for at, value, mode in keys))
                              for anchor, keys in PUNCH_INS)
            add_punch_ins(editor, clip, punch_ins)
        words = ("this", "is", "the", "real", "secret", "of", "every", "good", "editor")
        cues = []
        for number in range(14):  # Nine words in 2.1 s, three-word cards of 0.7 s (the shortest kept): 42 cards.
            start = number * 2130
            spoken = [(start + 236 * k, start + 236 * (k + 1), words[(number + k) % len(words)]) for k in range(9)]
            cues.append((start, start + 2124, " ".join(word for _a, _b, word in spoken), spoken))
        editor.insert_caption_template(default_caption(editor.project), cues)
        editor.apply_caption_style("serif_accent", options={"enter": "rise", "words": 3})
        return editor.project

    def export(self, project, name):
        """(peak FFmpeg memories, picture graphs) of a fast export (Export Media's path)."""
        watch = _PeakMemory()
        graphs = []
        real_graph = engine._build_graph

        def keep(*args, **kwargs):
            result = real_graph(*args, **kwargs)
            if kwargs.get("include_video", True):
                graphs.append(result[1])
            return result
        target = self.root / f"{name}.mp4"
        # A part's budget of 1 GB (a PC with 4 GB of RAM) and plenty free: the parts are cut by the estimate alone.
        with mock.patch.object(engine.proc_guard, "popen", watch.popen(engine.proc_guard.popen)), \
                mock.patch.object(engine, "_build_graph", keep), \
                mock.patch.object(engine, "PART_MEMORY_BYTES", PART_BUDGET), \
                mock.patch.object(engine, "available_memory_bytes", return_value=64 * 1024**3), \
                mock.patch.dict(hardware._decoders), mock.patch.dict(engine._SOURCE_DECODE):
            engine.render_project(project, target, overwrite=True, fast=True)
        self.assertTrue(target.is_file())
        return watch.peaks(), graphs

    def test_a_short_with_punch_ins_and_rising_captions_exports_in_bounded_memory(self):
        project = self.short()
        cards = [clip for clip in project.clips if project.source(clip.source_id).media_type == "Graphic"]
        self.assertGreaterEqual(len(cards), 40)
        self.assertTrue(all(any(effect.kind == "transform" and effect.keyframes.get("y") for effect in clip.effects)
                            for clip in cards), "Every card rises in")
        peaks, graphs = self.export(project, "short")
        for graph in graphs:
            pieces = len(re.findall(r"\[\d+:v:0\]trim=start=", graph))
            self.assertLessEqual(graph.count("perspective="), 2 * pieces, "One warp (and its alpha) per piece")
        self.assertTrue(peaks)
        # Each FFmpeg within its part's budget (the estimate may be a little short: 30 % room).
        self.assertLess(max(peaks), PART_BUDGET * 1.3, f"Peak FFmpeg memory {max(peaks) // 2**20} MB")


if __name__ == "__main__":
    unittest.main()
