"""Selected frames/audio equal the original global-clock graph, not a subproject."""
from copy import deepcopy
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from effects import Keyframe, new_effect
import media_engine as engine
from project import Clip, Editor, Project
from render_ranges import FrameRange, prepare_range, range_identity
from tests import _modal_guard

_modal_guard.install()  # A dialog nobody answers fails the test instead of blocking the run (this module alone too).


@unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
class RangeRenderTests(unittest.TestCase):
    def tool(self, args):
        return subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", *args],
            capture_output=True, check=True, timeout=40, **engine._process_options()).stdout

    def fixture(self, root, vfr=False):
        source = root / ("vfr.mkv" if vfr else "cfr.mkv")
        self.tool(["-f", "lavfi", "-i", "testsrc2=s=96x64:r=30000/1001:d=4",
            "-f", "lavfi", "-i", "sine=frequency=700:duration=4",
            *(["-vf", "select=not(eq(mod(n\\,5)\\,1))", "-fps_mode", "vfr"] if vfr else []),
            "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source)])
        project = Project.new()
        project.width, project.height = 96, 64
        project.sources = [engine.probe_media(source)]
        transform = new_effect("transform")
        transform.keyframes["rotation"] = [Keyframe(0, 0), Keyframe(1500, 17)]
        color = new_effect("color")
        color.params.update(exposure=-.25, saturation=.8)
        project.clips = [Clip("first", project.sources[0].id, "v1", 17, 83, 1170, [color, transform]),
                         Clip("next", project.sources[0].id, "v1", 1187, 1500, 1300, [deepcopy(transform)])]
        project.clips[1].effect_offset_ms = 1170
        project.clips[0].audio_fade_in_ms = 100
        return project

    def raw_graph(self, project, root, name, window=None):
        inputs, graph = engine._build_graph(project, 96, 64,
            render_window=(window.first, window.stop) if window else None)
        audio = root / (name+".pcm")
        video = self.tool(["-filter_complex_threads", "4", *inputs, "-filter_complex", graph,
            "-map", "[video]", "-an", "-pix_fmt", "rgb24", "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1",
            "-map", "[audio]", "-vn", "-c:a", "pcm_f32le", "-f", "f32le", str(audio)])
        return video, audio.read_bytes()

    def test_global_clock_ranges_match_full_picture_and_pcm(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-range-reference-") as directory:
            root = Path(directory)
            for vfr in (False, True):
                project = self.fixture(root, vfr)
                for rate in (30, "30000/1001", "24000/1001"):
                    project.fps = rate
                    prefix = f"{vfr}-{str(rate).replace('/', '-')}"
                    full_video, full_audio = self.raw_graph(project, root, prefix)
                    for start, end in ((701, 1437), (17, 35), (17, 51), (1190, 1901)):
                        if math.ceil(start*project.frame_rate/1000) == math.ceil(end*project.frame_rate/1000):
                            with self.assertRaises(engine.MediaError):
                                FrameRange.from_ms(project, start, end)
                            continue
                        window = FrameRange.from_ms(project, start, end)
                        video, audio = self.raw_graph(project, root, f"{prefix}-{start}-{end}", window)
                        with self.subTest(vfr=vfr, rate=rate, start=start):
                            size = 96*64*3
                            self.assertEqual(video, full_video[window.first*size:window.stop*size])
                            first, stop = (round(n*48000/project.frame_rate)*8 for n in (window.first, window.stop))
                            self.assertEqual(audio, full_audio[first:stop], "Original audio history must remain exact")

    def test_cache_dependencies_cancellation_source_ownership_and_roundtrip(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-range-cache-") as directory:
            root = Path(directory)
            project = self.fixture(root)
            editor = Editor(project)
            editor.set_timeline_range(701, 1437)
            restored = Project.from_dict(editor.project.to_dict())
            self.assertEqual((restored.timeline_in_ms, restored.timeline_out_ms), (701, 1437))
            editor.undo()
            self.assertIsNone(editor.project.timeline_out_ms)
            editor.redo()
            window = FrameRange.from_ms(project, 701, 1000)
            cache = root / "cache"
            first = prepare_range(project, window, cache)
            with patch("media_engine.render_project", side_effect=AssertionError("Must reuse")):
                self.assertTrue(prepare_range(project, window, cache).cache_hit)
                project.clips[1].effects[0].params["opacity"] = .5
                self.assertTrue(prepare_range(project, window, cache).cache_hit)
            original_key = range_identity(project, window)
            project.clips[0].audio_gain_db = -6
            self.assertNotEqual(range_identity(project, window), original_key)
            cancel = threading.Event()
            cancel.set()
            with self.assertRaises(engine.RenderCancelled):
                prepare_range(project, window, cache, cancel_event=cancel)
            self.assertTrue(first.path.is_file())
            with self.assertRaises(engine.MediaError):
                FrameRange.from_ms(project, 1, 2)

    def test_working_ui_prepares_and_reuses_with_global_player_mapping(self):
        app = QApplication.instance() or QApplication([])
        from main_window import MainWindow
        import time
        with tempfile.TemporaryDirectory(prefix="cutroom-range-ui-") as directory:
            root = Path(directory)
            project = self.fixture(root)
            project.timeline_in_ms, project.timeline_out_ms = 701, 1437
            window = MainWindow(data_dir=root / "app", offer_recovery=False)
            window.editor.reset(project)
            window._refresh()
            def wait(seconds=180):
                # Only a stop for a job that never ends: the range renders below normal priority (media_engine
                # BACKGROUND_LOW_PRIORITY), and on a busy PC (15 Nov: a full suite and an export beside it) a
                # 1 s render took 47-336 s; the window's first preview also tests the graphics chip (7-25 s here).
                deadline = time.monotonic()+seconds
                while window.job:
                    app.processEvents()
                    time.sleep(.005)
                    self.assertLess(time.monotonic(), deadline, f"Still {window.range_status.text()!r}")
                app.processEvents()

            try:
                window.prepare_selected_range()
                wait()
                self.assertIn("ready", window.range_status.text())
                start = round(window._prepared_window.start_ms(project))
                window.preview._position_changed(100)
                self.assertEqual(window._playhead_ms, start+100)
                with patch("media_engine.render_project", side_effect=AssertionError("Cache hit expected")):
                    window.prepare_selected_range()
                    wait()
                self.assertIn("reused", window.range_status.text())
            finally:
                if window.job:  # A failed wait: closing now would ask "Cancel the running job?" in a modal box.
                    window.job.cancel()
                    stop = time.monotonic()+30
                    while window.job and time.monotonic() < stop:
                        app.processEvents()
                        time.sleep(.005)
                window.editor.mark_saved()
                window.close()
                app.processEvents()
                # The first preview's encoder test saves its record into the data folder on a thread
                # (hardware._later); on a busy PC (15 Nov) it wrote app\hardware-encoders.json while the folder was
                # being removed ("The directory is not empty").
                import hardware
                self.assertTrue(hardware.wait_for_later_test(120), "The encoder test never finished")

    def test_lossless_segments_match_direct_range_and_reuse_after_local_edit(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-segment-reference-") as directory:
            root = Path(directory)
            for vfr in (False, True):
                project = self.fixture(root, vfr)
                for rate in (30, "30000/1001", "24000/1001"):
                    project.fps = rate
                    project.clips[0].effects[0].params["exposure"] = -.25
                    window = FrameRange.from_ms(project, 101, 2400)
                    cache = root / f"cache-{vfr}-{str(rate).replace('/', '-')}"
                    result = prepare_range(project, window, cache)
                    reference = engine.render_project(project, root / f"ref-{vfr}-{str(rate).replace('/', '-')}.mp4",
                        frame_window=(window.first, window.stop))
                    def pixels(path, kind):
                        return self.tool(["-i", str(path), *( ["-an", "-pix_fmt", "rgba"] if kind == "video" else
                            ["-vn", "-c:a", "pcm_s16le"] ), "-f", "framemd5", "pipe:1"])
                    with self.subTest(vfr=vfr, rate=rate):
                        self.assertEqual(pixels(result.path, "video"), pixels(reference, "video"))
                        self.assertEqual(pixels(result.path, "audio"), pixels(reference, "audio"))
                        self.assertEqual(result.rendered_segments, 2)
                        # Clip 1 ends before the second segment starts.
                        project.clips[0].effects[0].params["exposure"] = -.5
                        changed = prepare_range(project, window, cache)
                        self.assertEqual(changed.reused_segments, 1)
                        self.assertEqual(changed.rendered_segments, 1)

    def test_sound_is_rendered_once_per_range_and_independently_of_the_picture(self):
        """Picture segments carry no sound; the range's sound is one cached file. A gain
        change re-renders only the sound, a colour change only the segment it touches."""
        with tempfile.TemporaryDirectory(prefix="cutroom-range-sound-") as directory:
            root = Path(directory)
            project = self.fixture(root)
            window = FrameRange.from_ms(project, 101, 2400)
            cache = root / "cache"
            first = prepare_range(project, window, cache)
            self.assertEqual((first.rendered_segments, first.reused_segments, first.rendered_sound), (2, 0, True))
            self.assertEqual(len(list(cache.glob("segment_*.nut"))), 2)
            self.assertEqual(len(list(cache.glob("sound_*.nut"))), 1)
            def streams(path):
                return subprocess.run(
                    [shutil.which("ffprobe"), "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)],
                    capture_output=True, check=True, text=True, timeout=40, **engine._process_options()).stdout.split()
            self.assertEqual(streams(next(cache.glob("segment_*.nut"))), ["video"], "Segments are picture only")
            self.assertEqual(streams(next(cache.glob("sound_*.nut"))), ["audio"])
            project.clips[0].audio_gain_db = -6.0
            louder = prepare_range(project, window, cache)
            self.assertEqual((louder.rendered_segments, louder.reused_segments, louder.rendered_sound), (0, 2, True),
                             "A sound edit keeps every picture segment and renders the sound again")
            self.assertNotEqual(first.path, louder.path)
            project.clips[0].effects[0].params["exposure"] = -.5
            graded = prepare_range(project, window, cache)
            self.assertEqual((graded.rendered_segments, graded.reused_segments, graded.rendered_sound), (1, 1, False),
                             "A picture edit renders the segment it touches and keeps the sound")
            reference = engine.render_project(project, root / "reference.mp4", frame_window=(window.first, window.stop))
            def pixels(path, kind):
                return self.tool(["-i", str(path), *( ["-an", "-pix_fmt", "rgba"] if kind == "video" else
                    ["-vn", "-c:a", "pcm_s16le"] ), "-f", "framemd5", "pipe:1"])
            self.assertEqual(pixels(graded.path, "video"), pixels(reference, "video"))
            self.assertEqual(pixels(graded.path, "audio"), pixels(reference, "audio"))

    def test_inflight_cancel_reaps_process_and_never_publishes_partial_range(self):
        import time
        with tempfile.TemporaryDirectory(prefix="cutroom-range-cancel-") as directory:
            root = Path(directory)
            project = self.fixture(root)
            project.width, project.height = 960, 640
            cancel, started = threading.Event(), threading.Event()
            processes = []
            original = subprocess.Popen
            def launch(*args, **kwargs):
                child = original(*args, **kwargs)
                if "-progress" in args[0]:
                    processes.append(child)
                    started.set()
                return child
            timer = threading.Thread(target=lambda: (started.wait(10), time.sleep(.04), cancel.set()))
            before = time.monotonic()
            timer.start()
            try:
                with patch("media_engine.subprocess.Popen", side_effect=launch):
                    with self.assertRaises(engine.RenderCancelled):
                        prepare_range(project, FrameRange.from_ms(project, 100, 2400), root / "cache", cancel_event=cancel)
            finally:
                timer.join(12)
            self.assertLess(time.monotonic()-before, 5)
            self.assertTrue(processes)
            self.assertTrue(all(p.poll() is not None for p in processes))
            self.assertFalse(list((root / "cache").glob("preview_*.mp4")))
            self.assertFalse(list((root / "cache").glob(".range-*")))

    def test_epoch_rejects_retired_publication_and_clear_preserves_imported_preview(self):
        from cache_ownership import advance_cache_epoch
        app = QApplication.instance() or QApplication([])
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom-range-reset-") as directory:
            root = Path(directory)
            project = self.fixture(root)
            cache = root / "app" / "cache"
            cache.mkdir(parents=True)
            original = engine.render_project
            def reset_after_render(*args, **kwargs):
                result = original(*args, **kwargs)
                advance_cache_epoch(cache)
                return result
            span = FrameRange.from_ms(project, 701, 1437)
            with patch("media_engine.render_project", side_effect=reset_after_render):
                with self.assertRaises(engine.RenderCancelled):
                    prepare_range(project, span, cache, use_segments=False)
            self.assertFalse(list(cache.glob("preview_*.mp4")))
            result = prepare_range(project, span, cache)
            source_bytes = result.path.read_bytes()
            imported = engine.probe_media(result.path)
            project.sources.append(imported)
            project.clips.append(Clip("imported-preview", imported.id, "v2", 0, 0, 300))
            window = MainWindow(data_dir=root / "app", offer_recovery=False)
            try:
                window.editor.reset(project)
                window._refresh()
                window.clear_cache()
                self.assertEqual(result.path.read_bytes(), source_bytes)
                self.assertFalse(list(cache.glob("segment_*.nut")))
                self.assertTrue(list(cache.glob(".source-pin-preview_*.mp4")))
            finally:
                window.editor.mark_saved()
                window.close()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
