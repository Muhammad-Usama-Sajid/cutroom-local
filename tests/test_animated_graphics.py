"""Animated graphics rendered frame by frame: drifting / boiling noise, keyframed shape
paths and particles become image sequences for exports and live playback, single frames
for paused frames; a windowed render seeks the sequence to its window. Paused frames,
exports and the model agree; everything is deterministic by seed and time."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from composition_rendering import raster_items, render_rasters
from effects import Graphic, validate_graphic
from graphics_renderer import is_animated, particles_at, path_nodes_at, render_graphic, sequence_frames
from live_playback import LivePlayback
import file_moves
import media_engine as engine
from project import Editor, Project


def rgb_bytes(path):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    stride = image.bytesPerLine()
    data = bytes(image.constBits())
    width = image.width() * 3
    return b"".join(data[row * stride:row * stride + width] for row in range(image.height()))


def frames(path, width, height):
    out = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt", "rgb24",
                          "pipe:1"], check=True, capture_output=True, timeout=300, **engine._process_options()).stdout
    size = width * height * 3
    return [out[i:i + size] for i in range(0, len(out), size)]


def mean_difference(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class AnimatedGraphicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-animated-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, graphics, duration_ms=2000, fps=10):
        project = Project.new()
        project.width, project.height, project.fps = 96, 64, fps
        editor = Editor(project)
        tracks = ["v1", "v2"]
        for number, graphic in enumerate(graphics):
            track = tracks[number] if number < 2 else editor.add_track("Video")
            editor.add_graphic(graphic, track, 0, duration_ms)
        return editor

    def test_model_renderer_and_determinism(self):
        still = Graphic(kind="noise", text="", x=0, y=0, width=96, height=64, color="#000000", gradient_color="#ffffff",
                        noise_scale=24, noise_seed=3)
        drifting = Graphic(**{**still.__dict__, "noise_speed": 60.0})
        boiling = Graphic(**{**still.__dict__, "noise_evolution": 1.0})
        self.assertFalse(is_animated(still))
        self.assertTrue(is_animated(drifting) and is_animated(boiling))
        self.assertEqual(sequence_frames(2000, 10), 20)
        self.assertEqual(sequence_frames(1001, "30000/1001"), 30)
        self.assertEqual(sequence_frames(1002, "30000/1001"), 31)
        for broken in (dict(noise_evolution=-1), dict(particle_count=0), dict(particle_life=0),
                       dict(path_keyframes=[[100, []]]), dict(path_keyframes=[[200, []], [100, []]])):
            with self.assertRaises(ValueError):
                validate_graphic(Graphic(**{**still.__dict__, "kind": "path" if "path_keyframes" in broken else "noise",
                                            "path_points": [[0, 0, 0, 0, 0, 0], [1, 1, 1, 1, 1, 1]], **broken}))
        a = rgb_bytes(render_graphic(drifting, 96, 64, self.root / "d0.png", 0.0))
        b = rgb_bytes(render_graphic(drifting, 96, 64, self.root / "d1.png", 1000.0))
        again = rgb_bytes(render_graphic(drifting, 96, 64, self.root / "d1b.png", 1000.0))
        self.assertGreater(mean_difference(a, b), 5, "The texture moved after one second")
        self.assertEqual(b, again, "Deterministic by time")
        self.assertEqual(a, rgb_bytes(render_graphic(still, 96, 64, self.root / "s0.png")), "At t=0 the drift is zero")
        boiled = rgb_bytes(render_graphic(boiling, 96, 64, self.root / "b1.png", 500.0))
        self.assertGreater(mean_difference(a, boiled), 5)
        # Path keyframes interpolate node by node and hold outside the keyframes.
        square = [[0.1, 0.1, 0.1, 0.1, 0.1, 0.1], [0.4, 0.1, 0.4, 0.1, 0.4, 0.1], [0.4, 0.4, 0.4, 0.4, 0.4, 0.4], [0.1, 0.4, 0.1, 0.4, 0.1, 0.4]]
        moved = [[v + (0.5 if i % 2 == 0 else 0.0) for i, v in enumerate(node)] for node in square]
        path = Graphic(kind="path", text="", x=0, y=0, width=96, height=64, color="#ff0000", path_points=square,
                       path_keyframes=[[0, square], [1000, moved]])
        validate_graphic(path)
        self.assertTrue(is_animated(path))
        self.assertEqual(path_nodes_at(path, -5), square)
        self.assertEqual(path_nodes_at(path, 2000), moved)
        halfway = path_nodes_at(path, 500)
        self.assertAlmostEqual(halfway[0][0], 0.35)
        self.assertAlmostEqual(halfway[0][1], 0.1)
        early = QImage(str(render_graphic(path, 96, 64, self.root / "p0.png", 0.0)))
        late = QImage(str(render_graphic(path, 96, 64, self.root / "p1.png", 1000.0)))
        self.assertGreater(early.pixelColor(24, 16).red(), 200, "The square sits left at t=0")
        self.assertEqual(late.pixelColor(24, 16).alpha(), 0, "...and has moved right at 1 s")
        self.assertGreater(late.pixelColor(72, 16).red(), 200)
        # Particles: deterministic, inside the box, moving with time.
        snow = Graphic(kind="particles", text="", x=0, y=0, width=96, height=64, color="#ffffff", particle_count=40,
                       particle_size=4, particle_speed=40, particle_gravity=10, particle_life=2.0, particle_seed=5)
        validate_graphic(snow)
        first, second = particles_at(snow, 500.0), particles_at(snow, 500.0)
        self.assertEqual(first, second)
        self.assertTrue(all(0 <= x <= 96 for x, _y, _a, _c, _j in first))
        self.assertNotEqual(particles_at(snow, 900.0), first)
        one = rgb_bytes(render_graphic(snow, 96, 64, self.root / "n0.png", 500.0))
        two = rgb_bytes(render_graphic(snow, 96, 64, self.root / "n1.png", 900.0))
        self.assertGreater(sum(one), 0)
        self.assertGreater(mean_difference(one, two), 0.5)

    def test_a_sequence_folder_a_virus_scanner_holds_is_waited_out(self):
        """17 Nov 2026: an export failed with "Access is denied" when the finished sequence folder was moved into
        the raster cache while a virus scanner looked at it; the move now waits it out (file_moves)."""
        snow = Graphic(kind="particles", text="", x=0, y=0, width=96, height=64, color="#ffffff", particle_count=20,
                       particle_size=4, particle_speed=30, particle_gravity=10, particle_life=1.5)
        editor = self.project([snow], duration_ms=1000)
        real = os.replace
        refusals = [PermissionError(5, "Access is denied")]

        def held(source, target):
            if refusals and Path(target).name.startswith("seq-"):
                raise refusals.pop()
            return real(source, target)
        with mock.patch.object(engine, "RASTER_CACHE_DIR", self.root / "held"),                 mock.patch.object(file_moves.os, "replace", side_effect=held),                 mock.patch.object(file_moves.time, "sleep"):
            engine.render_project(editor.project, self.root / "held.nut", intermediate=True)
        self.assertEqual(refusals, [], "the folder was held once")
        self.assertTrue([folder for folder in (self.root / "held").glob("seq-*") if (folder / ".complete").is_file()])

    def test_export_sequence_matches_paused_frames_and_windowed_render_seeks(self):
        noise = Graphic(kind="noise", text="", x=0, y=0, width=96, height=64, color="#000000", gradient_color="#ffffff",
                        noise_scale=24, noise_seed=3, noise_speed=50.0)
        snow = Graphic(kind="particles", text="", x=0, y=0, width=96, height=64, color="#ffffff", gradient_color="#ff8800",
                       particle_count=60, particle_size=5, particle_speed=30, particle_gravity=10, particle_life=1.5)
        editor = self.project([noise, snow])
        project = editor.project
        engine.RASTER_CACHE_DIR = self.root / "rasters"
        try:
            movie = engine.render_project(project, self.root / "animated.nut", intermediate=True)
            rendered = frames(movie, 96, 64)
            self.assertEqual(len(rendered), 20)
            self.assertGreater(mean_difference(rendered[0], rendered[10]), 3, "The export changes over time")
            sequences = list((self.root / "rasters").glob("seq-*"))
            self.assertEqual(len(sequences), 2, "One cached sequence per animated graphic")
            self.assertTrue(all((folder / ".complete").is_file() and len(list(folder.glob("f*.png"))) == 20 for folder in sequences))
            # Paused frames render just that frame and equal the export (an ffv1 4:2:0 intermediate:
            # chroma subsampling leaves a small difference; a neighbouring frame would be far off).
            for position in (0, 500, 1300):
                paused = rgb_bytes(engine.render_frame(project, position, self.root / f"paused-{position}.png", overwrite=True))
                index = position // 100
                own = mean_difference(paused, rendered[index])
                self.assertLessEqual(own, 3.0, position)
                neighbour = rendered[index + 1] if index + 1 < len(rendered) else rendered[index - 1]
                self.assertGreater(mean_difference(paused, neighbour), own + 2, (position, own))
            singles = list((self.root / "rasters").glob("raster-*.png"))
            self.assertGreaterEqual(len(singles), 2, "Paused frames cached single pictures, not sequences")
            # A windowed render (frames 10-20) seeks the sequences and equals the full render.
            windowed = engine.render_project(project, self.root / "window.nut", intermediate=True, frame_window=(10, 20))
            self.assertEqual(frames(windowed, 96, 64), rendered[10:20])
            seeks, offsets = engine._window_seeks(project, 10)
            self.assertEqual(len(seeks), 2, "Both animated graphics seek as sequences")
            self.assertEqual(offsets, {})
            self.assertTrue(all(ticks == 10 for _ms, ticks in seeks.values()))
            paths = render_rasters([item for source in project.sources
                                    for item in raster_items(source.id, source, 96, 64, fps=project.fps)], self.root, [], None)
            inputs, graph = engine._build_graph(project, 96, 64, source_paths=paths)
            self.assertEqual(inputs.count("-framerate"), 2, "Sequence inputs carry the sequence rate")
            # A still is cloned for its whole length (tpad ... stop_duration); a moving clip's two-frame end hold
            # (tpad ... stop=2, the black-frame fix of 18 Nov 2026) is not a clone.
            self.assertNotIn("tpad=stop_mode=clone:stop_duration", graph, "Sequences are not cloned stills")
            # The second export reuses the cached sequences (no frame files rewritten).
            stamps = sorted(p.stat().st_mtime_ns for folder in sequences for p in folder.glob("f*.png"))
            engine.render_project(project, self.root / "again.nut", intermediate=True)
            self.assertEqual(sorted(p.stat().st_mtime_ns for folder in sequences for p in folder.glob("f*.png")), stamps)
        finally:
            engine.RASTER_CACHE_DIR = None

    def test_live_playback_uses_sequences_at_the_playback_size(self):
        noise = Graphic(kind="noise", text="", x=0, y=0, width=96, height=64, color="#000000", gradient_color="#ffffff",
                        noise_scale=24, noise_seed=3, noise_speed=50.0)
        editor = self.project([noise])
        project = editor.project
        project.width, project.height = 1920, 1280  # Large sequence: live rasters at the playback size.
        for source in project.sources:
            source.graphic.width, source.graphic.height = 1920, 1280
        project.validate()
        live = LivePlayback(self.root / "live")
        try:
            built = live._build({"token": 1, "project": project, "position": 0, "height": 64, "bypass": False, "audio": False})
            folders = list((self.root / "live").glob(".live-seq-*"))
            self.assertEqual(len(folders), 1)
            pictures = list(folders[0].glob("f*.png"))
            self.assertEqual(len(pictures), 20)
            self.assertEqual((QImage(str(pictures[0])).width(), QImage(str(pictures[0])).height()), (96, 64))
            self.assertIn("-framerate", built["video"][0])
            again = live._build({"token": 2, "project": project, "position": 500, "height": 64, "bypass": False, "audio": False})
            self.assertEqual(list((self.root / "live").glob(".live-seq-*")), folders, "The sequence is reused")
            for path in built["temporary"] + again["temporary"]:
                Path(path).unlink(missing_ok=True)
            live.stop()
            self.assertEqual(list((self.root / "live").glob(".live-seq-*")), [], "Stop removes the sequence folder")
        finally:
            live.stop()


if __name__ == "__main__":
    unittest.main()
