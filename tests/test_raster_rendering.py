"""Graphic rasters for renders: rendered in parallel, kept in a persistent digest cache when
one is configured (reused by later paused frames / exports, pruned, cleared), temporary
otherwise; the window points the engine at <cache>/rasters and Clear Preview Cache empties it."""

import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import composition_rendering as rendering
from effects import Graphic
from graphics_renderer import raster_digest
import media_engine as engine
from project import Clip, Editor, Project, Source


def caption(n, **overrides):
    values = dict(text=f"Caption {n} with an outline", x=10, y=100, width=300, height=60, font_size=28,
                  stroke_width=2.0 if n % 2 else 0.0, reveal_cps=20.0 if n % 3 == 0 else 0.0)
    values.update(overrides)
    return Graphic(**values)


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class RasterRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.previous = engine.RASTER_CACHE_DIR
        engine.RASTER_CACHE_DIR = None

    def tearDown(self):
        engine.RASTER_CACHE_DIR = self.previous

    def test_parallel_temporary_rasters(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_rasters_") as folder:
            items = [(f"g{n}", caption(n), 320, 180) for n in range(12)]
            items.append(("g3:highlight", caption(3, color="#ff0000"), 320, 180))
            temporary = []
            paths = rendering.render_rasters(items, folder, temporary, None)
            self.assertEqual(set(paths), {item[0] for item in items})
            self.assertEqual(len(temporary), 13, "Temporary files are listed for cleanup")
            for key, path in paths.items():
                image = QImage(path)
                self.assertEqual((image.width(), image.height()), (320, 180), key)
                self.assertTrue(Path(path).stat().st_size > 100, key)

    def test_identical_layers_share_one_render_and_a_raster_placed_by_another_writer_is_kept(self):
        """Found by the full suite: two layers with the same look (repeated steps of a template) rendered the same
        cached raster in two threads, and the second rename onto it was refused on Windows ("Access is denied")."""
        from unittest import mock
        with tempfile.TemporaryDirectory(prefix="cutroom_raster_twins_") as folder:
            cache = Path(folder) / "rasters"
            engine.RASTER_CACHE_DIR = cache
            items = [(f"step{n}", caption(1), 320, 180) for n in range(4)] + [("other", caption(2), 320, 180)]
            calls = []
            import graphics_renderer
            real = graphics_renderer.render_graphic
            with mock.patch.object(graphics_renderer, "render_graphic",
                                   side_effect=lambda *args: (calls.append(args[0].text), real(*args))[1]):
                paths = rendering.render_rasters(items, folder, [], None)
            self.assertEqual(len(calls), 2, "One render per distinct raster")
            self.assertEqual(len({paths[f"step{n}"] for n in range(4)}), 1)
            self.assertNotEqual(paths["other"], paths["step0"])
            self.assertEqual(list(cache.glob("*.part")), [])
            # Another writer placed the file first and Windows refuses the rename: the file there is kept.
            target = Path(paths["step0"])
            part = target.with_name("twin.part")
            part.write_bytes(b"x")
            with mock.patch.object(rendering.os, "replace", side_effect=PermissionError(5, "Access is denied")):
                rendering._place(part, target)
            self.assertTrue(target.stat().st_size > 100, "The placed raster is kept")

    def test_persistent_cache_reuse_prune_and_render_frame(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_raster_cache_") as folder:
            cache = Path(folder) / "rasters"
            engine.RASTER_CACHE_DIR = cache
            items = [(f"g{n}", caption(n), 320, 180) for n in range(6)]
            temporary = []
            first = rendering.render_rasters(items, folder, temporary, None)
            self.assertEqual(temporary, [], "Cached rasters are not temporaries")
            files = sorted(cache.glob("raster-*.png"))
            self.assertEqual(len(files), 6)
            self.assertEqual(list(cache.glob("*.part")), [])
            self.assertEqual(Path(first["g0"]).name, f"raster-{raster_digest(caption(0), 320, 180)}.png")
            stamps = {p: p.stat().st_mtime_ns for p in files}
            time.sleep(0.02)
            second = rendering.render_rasters(items + [("g6", caption(6), 320, 180)], folder, temporary, None)
            self.assertEqual({k: v for k, v in second.items() if k != "g6"}, first)
            self.assertEqual({p: p.stat().st_mtime_ns for p in files}, stamps, "Cached rasters are not re-rendered")
            self.assertEqual(len(list(cache.glob("raster-*.png"))), 7)
            self.assertEqual(rendering.prune_raster_cache(cache, limit=4), 3)
            self.assertEqual(len(list(cache.glob("raster-*.png"))), 4)
            self.assertTrue(Path(second["g6"]).is_file(), "The newest raster survives pruning")
            # A paused frame uses the cache: the second render of the same frame adds no raster.
            project = Project.new()
            project.width, project.height, project.fps = 320, 180, 10
            project.sources = [Source("s", "", "Caption", "Graphic", 2000, True, False, 320, 180,
                                      graphic=caption(1, highlight_color="#ffd54a"))]
            project.clips = [Clip("c", "s", "v1", 0, 0, 2000)]
            engine.render_frame(project, 500, Path(folder) / "a.png", overwrite=True)
            count = len(list(cache.glob("raster-*.png")))
            self.assertGreaterEqual(count, 6, "The plain raster and its highlight variant were cached")
            engine.render_frame(project, 700, Path(folder) / "b.png", overwrite=True)
            self.assertEqual(len(list(cache.glob("raster-*.png"))), count)
            self.assertEqual(rendering.prune_raster_cache(cache, limit=0), count)

    def test_window_configures_and_clears_the_cache(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom_raster_window_") as folder:
            window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                self.assertEqual(engine.RASTER_CACHE_DIR, Path(folder) / "appdata" / "cache" / "rasters")
                engine.RASTER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                (engine.RASTER_CACHE_DIR / "raster-stale.png").write_bytes(b"x" * 200)
                window.clear_cache()
                self.assertEqual(list(engine.RASTER_CACHE_DIR.glob("raster-*.png")), [])
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
