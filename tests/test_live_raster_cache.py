"""The live builder's raster cache: caption / title PNGs are rendered once per content and
size, reused across starts and edits while playing, replaced when the graphic changes,
pruned by their bytes on disk (least recently used first, never what the Play being
prepared needs) and removed on stop."""

import os
from pathlib import Path
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from effects import Graphic
from live_playback import LivePlayback, raster_digest
from project import Clip, Editor, Project, Source


class LiveRasterCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def project(self, count=3, highlight=False):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        for n in range(count):
            graphic = Graphic(text=f"Caption {n}", x=10, y=100, width=300, height=60, font_size=30,
                              highlight_color="#ffd54a" if highlight else "")
            project.sources.append(Source(f"g{n}", "", f"Caption {n}", "Graphic", 2000, True, False, 320, 180, graphic=graphic))
            project.clips.append(Clip(f"c{n}", f"g{n}", "v1", n * 2000, 0, 2000))
        project.validate()
        return project

    def request(self, project, position=0):
        return {"token": 1, "project": project, "position": position, "height": 180, "bypass": False, "audio": False}

    def test_rasters_are_reused_replaced_pruned_and_cleared(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_live_cache_") as folder:
            live = LivePlayback(Path(folder))
            try:
                project = self.project()
                first = live._build(self.request(project))
                rasters = sorted(Path(folder).glob(".live-raster-*.png"))
                self.assertEqual(len(rasters), 3)
                from PySide6.QtGui import QImage
                self.assertEqual((QImage(str(rasters[0])).width(), QImage(str(rasters[0])).height()), (320, 180),
                                 "Full size when the playback height equals the sequence height")
                small = LivePlayback(Path(folder) / "small")
                try:
                    small._build({**self.request(project), "height": 90})
                    tiny = sorted((Path(folder) / "small").glob(".live-raster-*.png"))
                    self.assertEqual((QImage(str(tiny[0])).width(), QImage(str(tiny[0])).height()), (320, 180),
                                     "A small sequence keeps full-size rasters (they match paused frames exactly)")
                    big = self.project(count=1)
                    big.width, big.height = 1920, 1080
                    big.sources[0].graphic.font_size = 90
                    small._build({**self.request(big), "height": 540})
                    large = [p for p in (Path(folder) / "small").glob(".live-raster-*.png") if p not in tiny]
                    self.assertEqual(len(large), 1)
                    self.assertEqual((QImage(str(large[0])).width(), QImage(str(large[0])).height()), (960, 540),
                                     "A large sequence rasters at the playback size")
                finally:
                    small.stop()
                    small.deleteLater()
                self.assertEqual(len(live._raster_cache), 3)
                self.assertTrue(all(str(p) not in map(str, first["temporary"]) for p in rasters), "Cached rasters outlive the request")
                stamps = {p: p.stat().st_mtime_ns for p in rasters}
                time.sleep(0.02)
                live._build(self.request(project, position=2500))  # Later start: fewer clips, same rasters.
                self.assertEqual({p: p.stat().st_mtime_ns for p in rasters}, stamps, "Nothing re-rendered")
                self.assertEqual(len(live._raster_cache), 3)
                # Editing one caption's text renders only that one anew; the highlight variant adds its own.
                edited = self.project()
                edited.sources[1].graphic.text = "Changed"
                edited.sources[2].graphic.highlight_color = "#ffd54a"
                live._build(self.request(edited))
                # +1 changed text, +1 caption 2 (its colour field changed) and +1 its highlight variant.
                self.assertEqual(len(live._raster_cache), 6)
                self.assertEqual({p: p.stat().st_mtime_ns for p in rasters}, stamps)
                self.assertNotEqual(raster_digest(project.sources[1].graphic, 320, 180), raster_digest(edited.sources[1].graphic, 320, 180))
                self.assertEqual(raster_digest(project.sources[0].graphic, 320, 180), raster_digest(edited.sources[0].graphic, 320, 180))
                self.assertNotEqual(raster_digest(project.sources[0].graphic, 320, 180), raster_digest(project.sources[0].graphic, 640, 360),
                                    "The size is part of the key")
                # Pruning (on insert) is by bytes on disk: over the cap, the least recently used rasters go,
                # never the ones the sequence being prepared needs.
                self.assertEqual(live.cached_raster_bytes(), sum(p.stat().st_size for p in Path(folder).glob(".live-raster-*.png")))
                older = dict(live._raster_bytes)
                fresh = self.project(count=2)
                for number, source in enumerate(fresh.sources):
                    source.graphic.text = f"Fresh {number}"
                fresh_digests = [raster_digest(s.graphic, 320, 180) for s in fresh.sources]
                live.raster_cache_bytes = 1
                live._build(self.request(fresh))
                self.assertEqual(set(live._raster_cache), set(fresh_digests), "Over the cap, what this Play needs stays")
                self.assertEqual(len(list(Path(folder).glob(".live-raster-*.png"))), 2)
                # Room for the three rasters of the first project plus one more: the least recently used
                # fresh raster goes, the other stays.
                needed = [raster_digest(s.graphic, 320, 180) for s in project.sources]
                live.raster_cache_bytes = sum(older[d] for d in needed) + live._raster_bytes[fresh_digests[1]]
                live._build(self.request(project))
                self.assertEqual(list(live._raster_cache), [fresh_digests[1], *needed])
                self.assertLessEqual(live.cached_raster_bytes(), live.raster_cache_bytes)
                live.stop()
                self.assertEqual(live._raster_cache, {})
                self.assertEqual(list(Path(folder).glob(".live-raster-*.png")), [])
            finally:
                live.stop()
                live.deleteLater()
                self.app.processEvents()

    def test_a_talk_with_more_captions_than_the_old_limit_keeps_every_raster_its_play_needs(self):
        """Before: the cache kept 600 rasters by count, so a Play of 650 captions rastered them all, then
        deleted the 50 least recently made - among them the ones its first window was about to read."""
        with tempfile.TemporaryDirectory(prefix="cutroom_live_cache_") as folder:
            live = LivePlayback(Path(folder))
            try:
                project = self.project(count=650)
                built = live._build(self.request(project))
                digests = {raster_digest(s.graphic, 320, 180) for s in project.sources}
                self.assertTrue(digests <= set(live._raster_cache), "Every caption's raster is cached")
                self.assertEqual(len(list(Path(folder).glob(".live-raster-*.png"))), 650)
                first = built["video"][0]
                inputs = [Path(first[i + 1]) for i in range(len(first) - 1) if first[i] == "-i"]
                self.assertGreater(len(inputs), 0)
                self.assertTrue(all(path.is_file() for path in inputs), "The first window's rasters all exist")
                self.assertLessEqual(live.cached_raster_bytes(), live.raster_cache_bytes)
            finally:
                live.stop()
                live.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
