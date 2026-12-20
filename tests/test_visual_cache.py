"""Cache reuse is a rendered-pixel contract, not just equal hash strings."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from canvas_view import CanvasView
from effects import Graphic, Keyframe, new_effect
import frame_identity as identity
from live_preview import LivePreview
import media_engine as engine
from project import Clip, Editor, Marker, Project
from project_store import load_project, save_project


class VisualCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not shutil.which("ffmpeg"):
            raise unittest.SkipTest("Existing FFmpeg required")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom-cache-fixture-")
        cls.source = Path(cls.fixtures.name) / "pattern.mp4"
        cls.tool(["-f", "lavfi", "-i", "testsrc2=s=160x90:r=30000/1001:d=2",
                  "-f", "lavfi", "-i", "sine=f=440:r=48000:d=2", "-c:v", "libx264",
                  "-threads", "1", "-c:a", "aac", "-shortest", str(cls.source)])
        cls.vfr = Path(cls.fixtures.name) / "vfr.mkv"
        cls.tool(["-i", str(cls.source), "-vf", "select=not(eq(mod(n\\,5)\\,1))",
                  "-an", "-fps_mode", "vfr", "-c:v", "ffv1", str(cls.vfr)])

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    @classmethod
    def tool(cls, args):
        return subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", *args],
                              capture_output=True, check=True, timeout=60,
                              creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0).stdout

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-cache-")
        self.root = Path(self.temporary.name)
        self.project = Project.new()
        self.project.width, self.project.height, self.project.fps = 160, 90, 30
        self.project.sources = [engine.probe_media(self.source)]
        self.project.clips = [Clip("picture", self.project.sources[0].id, "v1", 0, 0, 1500)]
        self.live = LivePreview(self.root / "cache")
        self.ready, self.errors = [], []
        self.live.frameReady.connect(lambda path, token, elapsed: self.ready.append((Path(path), token, elapsed)))
        self.live.failed.connect(lambda message, token: self.errors.append((message, token)))

    def tearDown(self):
        self.assertTrue(self.live.stop())
        self.pump(lambda: self.live.job is None)
        self.live.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def pump(self, done, timeout=15):
        deadline = time.monotonic() + timeout
        while not done() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.002)
        self.app.processEvents()
        self.assertTrue(done(), "Worker did not drain in time")

    def request(self, project=None, position=700, **options):
        token = self.live.request(project or self.project, position, delay_ms=0, **options)
        self.pump(lambda: self.live.job is None and self.live.pending is None and not self.live.timer.isActive())
        self.assertEqual(self.errors, [])
        self.assertEqual(self.ready[-1][1], token)
        return self.ready[-1][0]

    @staticmethod
    def pixels(path):
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGBA8888)
        if image.isNull():
            raise AssertionError("No pixels")
        return image.width(), image.height(), bytes(image.constBits())

    def reference(self, project, position, actual, **options):
        expected = engine.render_frame(project, position, self.root / "reference.png", overwrite=True, **options)
        self.assertEqual(self.pixels(actual), self.pixels(expected))

    def test_equivalent_edits_reuse_exact_pixels_and_audio_playback_changes(self):
        with patch("live_preview.render_frame", wraps=engine.render_frame) as render:
            first = self.request()
            editor = Editor(deepcopy(self.project))
            editor.set_clip_audio("picture", gain_db=-6.0)
            changed = editor.project
            for project, position in ((self.project, 701), (changed, 700)):
                cached = self.request(project, position)
                self.assertEqual(cached, first)
                self.reference(project, position, cached)
            marked = deepcopy(changed)
            marked.markers.append(Marker("note", 200, "Invisible review note"))
            marked.name = "Renamed sequence"
            marked.sources[0].name = "Renamed source"
            self.assertEqual(self.request(marked), first)
            self.reference(marked, 700, first)
            editor.undo()
            self.assertEqual(self.request(editor.project), first)
            editor.redo()
            saved = self.root / "reopened.cutroom"
            save_project(editor.project, saved)
            self.assertEqual(self.request(load_project(saved)), first)
            self.assertEqual(render.call_count, 1)
        self.assertNotEqual(identity.playback_cache_key(self.project), identity.playback_cache_key(changed))
        outputs = [engine.render_project(p, self.root / f"audio-{i}.mp4")
                   for i, p in enumerate((self.project, changed))]
        import array
        energies = []
        for output in outputs:
            samples = array.array("f", self.tool(["-i", str(output), "-vn", "-f", "f32le", "pipe:1"]))
            energies.append(sum(value*value for value in samples) / len(samples))
        self.assertAlmostEqual((energies[1]/energies[0])**0.5, 10**(-6/20), delta=0.03)

    def test_visual_changes_invalidate_and_match_uncached_pixels(self):
        transform, mask, crop, color = (new_effect(kind) for kind in ("transform", "mask", "crop", "color"))
        transform.keyframes["x"] = [Keyframe(0, 0), Keyframe(1400, 30)]
        self.project.clips[0].effects = [mask, crop, color, transform]
        self.request()
        key = identity.visual_frame_identity(self.project, 700)[0]
        variants = []
        for effect, name, value in ((0, "w", .4), (1, "left", .2), (2, "exposure", -1)):
            p = deepcopy(self.project)
            p.clips[0].effects[effect].params[name] = value
            variants.append((p, {}))
        p = deepcopy(self.project)
        p.clips[0].effects[-1].keyframes["x"][1].value = 70
        variants.append((p, {}))
        p = deepcopy(self.project)
        p.clips[0].effects.reverse()
        variants.append((p, {}))
        p = deepcopy(self.project)
        p.track("v1").hidden = True
        variants.append((p, {}))
        p = deepcopy(self.project)
        p.width = 180
        variants.append((p, {}))
        variants.extend(((deepcopy(self.project), {"height": 46}), (deepcopy(self.project), {"bypass_effects": True})))
        for p, options in variants:
            with self.subTest(options=options, hidden=p.track("v1").hidden):
                self.assertNotEqual(identity.visual_frame_identity(p, 700, **options)[0], key)
                actual = self.request(p, **options)
                self.reference(p, 700, actual, **options)
        with patch.object(engine, "RENDER_CACHE_VERSION", engine.RENDER_CACHE_VERSION + 1):
            self.assertNotEqual(identity.visual_frame_identity(self.project, 700)[0], key)

    def test_text_fonts_layer_order_and_used_source_versions(self):
        editor = Editor(self.project)
        graphic_id = editor.add_graphic(Graphic("text"), track_id="v2", start_ms=0, duration_ms=1400)
        project = editor.project
        key = identity.visual_frame_identity(project, 700)[0]
        graphic = project.source(project.clip(graphic_id).source_id).graphic
        for field, value in (("text", "Changed title"), ("font_family", "Courier New")):
            p = deepcopy(project)
            setattr(p.source(p.clip(graphic_id).source_id).graphic, field, value)
            self.assertNotEqual(identity.visual_frame_identity(p, 700)[0], key)
            self.reference(p, 700, self.request(p))
        p = deepcopy(project)
        p.tracks[0], p.tracks[1] = p.tracks[1], p.tracks[0]
        self.assertNotEqual(identity.visual_frame_identity(p, 700)[0], key)
        local = self.root / "replacement.mp4"
        shutil.copyfile(self.source, local)
        p = deepcopy(self.project)
        p.sources[0].path = str(local)
        first = identity.visual_frame_identity(p, 700)[0]
        stat = local.stat()
        replacement = self.root / "new.mp4"
        shutil.copyfile(self.source, replacement)
        os.replace(replacement, local)
        os.utime(local, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertNotEqual(identity.visual_frame_identity(p, 700)[0], first, "Same size/mtime replacement must invalidate")
        local.unlink()
        self.live.request(p, 700, delay_ms=0)
        self.pump(lambda: bool(self.errors))

    def test_fractional_source_vfr_subframe_animation_and_clip_boundaries(self):
        self.project.sources = [engine.probe_media(self.vfr)]
        self.project.clips[0].source_id = self.project.sources[0].id
        transform = new_effect("transform")
        transform.keyframes["x"] = [Keyframe(0, 0), Keyframe(1000, 90)]
        self.project.clips[0].effects = [transform]
        self.project.clips[0].duration_ms = 650
        self.project.clips.append(Clip("next", self.project.sources[0].id, "v1", 650, 900, 500))
        keys = []
        for position in (1, 30, 620, 650, 680, 1100):
            actual = self.request(position=position)
            self.reference(self.project, position, actual)
            keys.append(identity.visual_frame_identity(self.project, position)[0])
        self.assertEqual(keys[3], keys[4])  # Both evaluate at exactly 667 ms.
        self.assertEqual(len(set(keys)), len(keys) - 1)
        # Nominal floor(30*30/1000) equals floor(1*30/1000); the shared
        # renderer actually samples 33 and 0 ms, including different animation.
        self.assertNotEqual(keys[0], keys[1])

    def test_outstanding_dedup_and_stale_noncooperative_worker(self):
        started, release = threading.Event(), threading.Event()
        def delayed(project, position, output, **kwargs):
            started.set()
            release.wait(3)
            image = QImage(16, 16, QImage.Format.Format_RGB32)
            image.fill(0xff000000 | position)
            image.save(str(output))
            return output
        with patch("live_preview.render_frame", side_effect=delayed) as render:
            self.live.request(self.project, 700, delay_ms=0)
            self.pump(started.is_set)
            token = self.live.request(self.project, 701, delay_ms=0)
            release.set()
            self.pump(lambda: self.live.job is None)
            self.assertEqual([r[1] for r in self.ready], [token])
            self.assertEqual(render.call_count, 1)
            self.ready.clear()
            started.clear()
            release.clear()
            self.live.request(self.project, 900, delay_ms=0)
            self.pump(started.is_set)
            newest = self.live.request(self.project, 1100, delay_ms=0)
            release.set()
            self.pump(lambda: self.live.job is None and self.live.pending is None and not self.live.timer.isActive())
            self.assertEqual([r[1] for r in self.ready], [newest])
            self.assertEqual(render.call_count, 3)
            self.assertFalse(list((self.root / "cache").glob(".pending-*")))

    def test_scrub_keeps_in_flight_work_as_ordered_intermediate_frames(self):
        """Regression: newer requests used to cancel in-flight renders, so a
        continuous scrub presented nothing until the user stopped."""
        started, release = threading.Event(), threading.Event()
        def delayed(project, position, output, **kwargs):
            started.set()
            release.wait(3)
            image = QImage(16, 16, QImage.Format.Format_RGB32)
            image.fill(0xff000000 | position)
            image.save(str(output))
            return output
        events = []
        self.live.intermediateReady.connect(lambda path, token, elapsed: events.append(("intermediate", token, Path(path))))
        self.live.frameReady.connect(lambda path, token, elapsed: events.append(("ready", token, Path(path))))
        self.live.YOUNG_FRACTION = 0  # Exercise the keep-in-flight branch.
        with patch("live_preview.render_frame", side_effect=delayed) as render:
            first = self.live.request(self.project, 300, delay_ms=0)
            self.pump(started.is_set)
            in_flight = self.live.job
            self.live.request(self.project, 900, delay_ms=0)   # superseded while pending
            newest = self.live.request(self.project, 1300, delay_ms=0)
            self.assertIs(self.live.job, in_flight)
            self.assertFalse(in_flight.cancel_event.is_set(), "A newer request must not cancel in-flight work")
            started.clear()
            release.set()
            self.pump(lambda: self.live.job is None and self.live.pending is None and not self.live.timer.isActive())
        kinds = [(kind, token) for kind, token, _ in events]
        self.assertEqual(kinds, [("intermediate", first), ("ready", newest)])
        self.assertEqual(render.call_count, 2, "Only the in-flight and the newest request render")
        self.assertTrue(events[0][2].is_file(), "Intermediate work is published to the cache")
        self.assertNotEqual(events[0][2], events[1][2])
        # The intermediate frame is now a cache hit for its own position.
        self.ready.clear()
        with patch("live_preview.render_frame", side_effect=AssertionError("should be cached")):
            self.live.request(self.project, 300, delay_ms=0)
            self.pump(lambda: bool(self.ready))
        self.assertEqual(self.ready[-1][0], events[0][2])

    def test_young_in_flight_is_abandoned_once_but_scrubbing_cannot_starve(self):
        gates, calls = [threading.Event() for _ in range(3)], []
        def delayed(project, position, output, **kwargs):
            gate = gates[len(calls)]  # One gate per render call: no release race.
            calls.append(position)
            gate.wait(3)
            image = QImage(16, 16, QImage.Format.Format_RGB32)
            image.fill(0xff000000 | position)
            image.save(str(output))
            return output
        self.live._expected_ms = 60_000.0  # Every in-flight render counts as young.
        with patch("live_preview.render_frame", side_effect=delayed):
            self.live.request(self.project, 300, delay_ms=0)
            self.pump(lambda: len(calls) == 1)
            young = self.live.job
            self.live.request(self.project, 900, delay_ms=0)
            self.assertTrue(young.cancel_event.is_set(), "A just-started render yields to the newest request")
            gates[0].set()
            self.pump(lambda: len(calls) == 2 and self.live.job is not None)  # 900 started from the cancel.
            kept = self.live.job
            newest = self.live.request(self.project, 1300, delay_ms=0)
            self.assertFalse(kept.cancel_event.is_set(), "Never abandon twice in a row")
            gates[1].set()
            gates[2].set()
            self.pump(lambda: self.live.job is None and self.live.pending is None and not self.live.timer.isActive())
        self.assertEqual(self.ready[-1][1], newest)

    def test_paint_metrics_and_bounded_owned_cache(self):
        canvas = CanvasView()
        canvas.show()
        canvas.framePresented.connect(self.live.mark_presented)
        self.live.frameReady.connect(lambda path, token, elapsed: canvas.set_image(QImage(path), token))
        self.request()
        self.pump(lambda: "presented_ms" in self.live.metrics[self.live.generation])
        metrics = self.live.metrics[self.live.generation]
        self.assertGreaterEqual(metrics["presented_ms"], metrics["render_ready_ms"])
        canvas.close()
        canvas.deleteLater()
        cache = self.root / "cache"
        unrelated = cache / "frame_family.png"
        unrelated.write_bytes(b"keep this unrelated file")
        keep = cache / ("frame_" + "f"*64 + ".png")
        keep.write_bytes(b"12345678")
        for i in range(5):
            (cache / f"frame_{i:064x}.png").write_bytes(b"12345678")
        (cache / ("frame_" + "a"*28 + ".png")).write_bytes(b"12345678")
        self.live.MAX_FILES, self.live.MAX_BYTES = 3, 24
        self.live._trim_cache(keep)
        self.assertTrue(keep.exists())
        self.assertTrue(unrelated.exists())
        owned = [p for p in cache.glob("frame_*.png") if p != unrelated]
        self.assertLessEqual(len(owned), 3)
        self.assertLessEqual(sum(p.stat().st_size for p in owned), 24)

    def test_cache_artifact_explicitly_imported_as_media_is_never_evicted(self):
        cache = self.root / "cache"
        source = cache / ("frame_" + "a"*64 + ".png")
        image = QImage(16, 16, QImage.Format.Format_RGB32)
        image.fill(0xff804020)
        image.save(str(source))
        protected_bytes = source.read_bytes()
        self.project.sources = [engine.probe_media(source)]
        self.project.clips[0].source_id = self.project.sources[0].id
        self.live.MAX_FILES, self.live.MAX_BYTES = 1, 1
        self.request()
        self.assertEqual(source.read_bytes(), protected_bytes)

    def test_clear_is_persistent_and_pinned_media_is_never_reused_or_replaced(self):
        first = self.request()
        self.live.protect_paths([str(first).upper() if os.name == "nt" else first])
        changed = QImage(160, 90, QImage.Format.Format_RGB32)
        changed.fill(0xff00ff00)
        changed.save(str(first))  # Simulate the owner's edit of that source.
        media_bytes = first.read_bytes()
        second = self.request()
        self.assertNotEqual(first, second)
        self.reference(self.project, 700, second)
        self.assertEqual(first.read_bytes(), media_bytes)
        self.live.clear_cache()
        self.assertTrue(first.exists())
        self.assertFalse(second.exists())
        third = self.request()
        self.assertNotIn(third, (first, second))
        self.reference(self.project, 700, third)
        reopened = LivePreview(self.root / "cache")
        frames = []
        reopened.frameReady.connect(lambda path, token, elapsed: frames.append(Path(path)))
        reopened.request(self.project, 700, delay_ms=0)
        self.pump(lambda: bool(frames))
        self.assertEqual(frames[-1], third)
        reopened.clear_cache()
        self.assertEqual(first.read_bytes(), media_bytes)
        self.assertFalse(third.exists())
        reopened.stop()
        reopened.deleteLater()

    def test_clear_during_noncooperative_render_cannot_republish(self):
        started, release = threading.Event(), threading.Event()
        def delayed(project, position, output, **kwargs):
            started.set()
            release.wait(3)
            image = QImage(16, 16, QImage.Format.Format_RGB32)
            image.fill(0xff008080)
            image.save(str(output))
            return output
        with patch("live_preview.render_frame", side_effect=delayed):
            self.live.request(self.project, 700, delay_ms=0)
            self.pump(started.is_set)
            self.live.clear_cache()
            release.set()
            self.pump(lambda: self.live.job is None)
        self.assertEqual(self.ready, [])
        self.assertFalse(list((self.root / "cache").glob("frame_*.png")))
        self.assertFalse(list((self.root / "cache").glob(".pending-*")))


if __name__ == "__main__":
    unittest.main()
