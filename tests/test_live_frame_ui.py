"""The main window shows edited paused frames through LivePreview only.

These checks bind the paused-frame worker, batch timeline drops, and Media Bin
file drops into the real MainWindow. Paused edits must never start the
playback/MP4 render path; that path stays reserved for Play Timeline and
Export. Physical Explorer dragging is covered by test_drag_drop; this file
feeds the same signals and drop events the widgets emit.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import MainWindow


class LiveFrameUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_live_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "moving-pattern.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "testsrc2=size=160x90:rate=10:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
             "-c:v", "libx264", "-threads", "1", "-crf", "12", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.fixture)],
            check=True, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        cls.audio_fixture = Path(cls.fixtures.name) / "voice.wav"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=2",
             "-c:a", "pcm_s16le", str(cls.audio_fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_live_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "pattern.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.window._error = Mock()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        self.window.live_preview.stop()
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def wait_idle(self):
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.app.processEvents()
        self.assertIsNone(self.window.job, "The media worker did not finish.")

    def wait_live(self):
        deadline = time.monotonic() + 30
        while (
            (self.window.live_preview.job or self.window.live_preview.pending is not None
             or self.window.live_preview.timer.isActive())
            and time.monotonic() < deadline
        ):
            self.app.processEvents()
            # qWait in a tight Python loop can retain the GIL while the Qt
            # worker/progress reader needs it. Yield Python between event pumps.
            time.sleep(.005)
        self.app.processEvents()
        self.assertIsNone(self.window.live_preview.job, "The paused-frame worker did not finish.")
        self.assertFalse(self.window.live_preview.timer.isActive())

    def import_media(self, paths):
        self.window.import_files([Path(str(path)) for path in paths])
        self.wait_idle()
        self.window._error.assert_not_called()

    def add_clip(self):
        self.import_media([self.media])
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        return self.window.editor.project.clips[0].id

    def live_latencies_ms(self):
        return sorted(
            int(metrics["render_ready_ms"])
            for metrics in self.window.live_preview.metrics.values()
            if "render_ready_ms" in metrics
        )

    def test_paused_edits_use_live_frames_and_never_render_playback(self):
        clip_id = self.add_clip()
        self.window.timeline.set_selected(clip_id)
        self.assertTrue(self.window._edit(lambda: self.window.editor.add_effect(clip_id, "blur")))
        effect_id = self.window.editor.project.clip(clip_id).effects[-1].id
        self.window.prepare_timeline(autoplay=False)
        self.wait_idle()
        self.window._error.assert_not_called()
        self.assertEqual(self.window._mode, "timeline")
        self.assertEqual(self.window._preview_revision, self.window.editor.revision)

        with patch("main_window.render_project", side_effect=RuntimeError("full render while paused")) as render_mock:
            self.window._edit(lambda: self.window.editor.update_effect(clip_id, effect_id, {"radius": 14.0}))
            self.wait_live()
            self.assertFalse(self.window.preview.canvas.image.isNull(), "No live paused frame was presented.")
            render_mock.assert_not_called()
            self.assertIn("Paused frame updated in", self.window.statusBar().currentMessage())
            # Another gesture re-renders only that paused frame again.
            self.window._edit(lambda: self.window.editor.update_effect(clip_id, effect_id, {"radius": 26.0}))
            self.wait_live()
            self.assertFalse(self.window.preview.canvas.image.isNull())
            self.assertIn("Paused frame updated in", self.window.statusBar().currentMessage())
        latencies = self.live_latencies_ms()
        self.assertTrue(latencies)
        # The quantitative latency assertions live in test_live_frame_engine;
        # here the bound only proves the paused path returned promptly instead
        # of hanging on a full-sequence render.
        self.assertLess(max(latencies), 20_000, "Paused-frame request did not return promptly.")
        self.window._error.assert_not_called()
        print("LIVE_FRAME_UI_TIMINGS", json.dumps(
            {"clip_ms": 2_000, "canvas": "160x90", "fps": 10,
             "live_frame_latencies_ms": latencies},
            sort_keys=True,
        ))
        print("LIVE_FRAME_UI_STAGES", json.dumps([
            {key: value for key, value in metric.items() if key != "requested_at"}
            for metric in self.window.live_preview.metrics.values()
        ]), flush=True)

    def test_timeline_batch_drop_is_one_undoable_edit(self):
        second = self.root / "second-pattern.mp4"
        shutil.copyfile(self.fixture, second)
        self.import_media([self.media, second])
        source_ids = [source.id for source in self.window.editor.project.sources]
        self.assertEqual(len(source_ids), 2, "Fixture setup expected two bin sources.")
        video_track = next(track for track in self.window.editor.project.tracks if track.kind == "Video")

        self.window._timeline_sources_dropped(source_ids, 0, video_track.id)
        self.wait_idle()
        clips = self.window.editor.project.clips
        self.assertEqual(len(clips), 2)
        self.assertEqual(clips[0].start_ms, 0)
        self.assertEqual(clips[1].start_ms, clips[0].end_ms)
        self.assertEqual(self.window.timeline.selected_clip_id, clips[0].id)
        self.assertIn("One undo step", self.window.statusBar().currentMessage())

        self.window.editor.undo()
        self.app.processEvents()
        self.assertEqual(self.window.editor.project.clips, [], "The batch drop must undo as one edit.")
        self.window.editor.redo()
        self.app.processEvents()
        self.assertEqual(len(self.window.editor.project.clips), 2)

        # Incompatible and locked drops are each rejected without any edit.
        self.import_media([self.audio_fixture])
        audio_id = self.window.editor.project.sources[-1].id
        self.window._timeline_sources_dropped([audio_id], clips[0].end_ms + 5_000, video_track.id)
        self.assertEqual(len(self.window.editor.project.clips), 2)
        self.assertEqual(self.window._error.call_count, 1)
        self.assertIn("no picture", self.window._error.call_args.args[1])

        self.window._edit(lambda: self.window.editor.set_track_state(video_track.id, locked=True))
        self.window._timeline_sources_dropped([audio_id], clips[0].end_ms + 5_000, video_track.id)
        self.assertEqual(len(self.window.editor.project.clips), 2)

    def test_media_bin_file_drop_imports_media_and_rejects_others(self):
        rejected = self.root / "notes.txt"
        rejected.write_text("no media here")
        self.window.media_table.filesDropped.emit([str(self.media), str(rejected)])
        self.wait_idle()
        self.assertEqual(self.window.media_table.rowCount(), 1)
        self.assertEqual(self.window.media_table.item(0, 1).text(), "Video")
        self.assertEqual(len(self.window.editor.project.sources), 1)
        self.assertIn("rejected", self.window.statusBar().currentMessage().lower())

    def test_media_bin_rejects_remote_url_drops(self):
        mime = QMimeData()
        mime.setUrls([QUrl("https://example.invalid/clip.mp4")])
        event = QDropEvent(
            QPointF(20, 20), Qt.DropAction.CopyAction, mime,
            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, QEvent.Type.Drop,
        )
        self.window.media_table.dropEvent(event)
        self.app.processEvents()
        self.assertEqual(self.window.media_table.rowCount(), 0)
        self.assertEqual(self.window.editor.project.sources, [], "Remote addresses must never import.")
        self.assertIn("local file", (self.window.statusBar().currentMessage() or "").lower())

    def test_clear_preview_cache_keeps_imported_cache_media_and_unrelated_files(self):
        cached_video = self.window.cache_dir / ("preview_" + "a"*64 + "_360.mp4")
        shutil.copyfile(self.fixture, cached_video)
        cached_image = self.window.live_preview.cache_dir / ("frame_" + "b"*64 + ".png")
        image = QImage(16, 16, QImage.Format.Format_RGB32)
        image.fill(0xffa04020)
        image.save(str(cached_image))
        self.import_media([cached_video, cached_image])
        expected = (cached_video.read_bytes(), cached_image.read_bytes())
        disposable_movie = self.window.cache_dir / ("preview_" + "c"*64 + "_360.mp4")
        disposable_frame = cached_image.with_name("frame_" + "d"*64 + ".png")
        unrelated = self.window.cache_dir / "preview_family.mp4"
        for path in (disposable_movie, disposable_frame, unrelated):
            path.write_bytes(b"owned test artifact" if path != unrelated else b"private media")
        before = self.window.editor.project.to_dict()
        self.window.clear_cache()
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertEqual((cached_video.read_bytes(), cached_image.read_bytes()), expected)
        self.assertFalse(disposable_movie.exists())
        self.assertFalse(disposable_frame.exists())
        self.assertEqual(unrelated.read_bytes(), b"private media")

    def test_seek_and_edit_update_paused_frame_while_a_job_and_heavy_render_run(self):
        """Regression: the monitor used to stay stale for a whole job.

        A long-running window job (stand-in for export/prep) holds the heavy
        render lock, as a real prep/export would. A seek and then an effect
        edit must each present a NEW paused frame before that job finishes.
        """
        import threading
        import media_engine
        clip_id = self.add_clip()
        self.window._mode = "timeline"
        release = threading.Event()
        holding = threading.Event()

        def long_job(cancel, _progress):
            with media_engine._HEAVY_RENDER_LOCK:
                holding.set()
                while not release.is_set() and not cancel.is_set():
                    time.sleep(.01)
            return None
        self.window._start_job(long_job, lambda _result: None, "Exporting sequence snapshot", "export")
        try:
            self.assertTrue(holding.wait(10))
            before = self.window.live_preview.generation
            self.window._seek_timeline(1200)
            token = self.window._live_token
            self.assertGreater(self.window.live_preview.generation, before,
                               "A seek during a job must request a NEW paused frame.")
            self.wait_live()
            self.assertIn("presented_ms", self.window.live_preview.metrics[token])
            self.assertIsNotNone(self.window.job, "The frame must arrive while the job still runs.")
            first = self.window.preview.canvas.image.copy()
            self.window._edit(lambda: self.window.editor.add_effect(clip_id, "blur"))
            effect_id = self.window.editor.project.clip(clip_id).effects[-1].id
            self.window._edit(lambda: self.window.editor.update_effect(clip_id, effect_id, {"radius": 20.0}))
            edited = self.window._live_token
            self.assertNotEqual(edited, token)
            self.wait_live()
            self.assertIn("presented_ms", self.window.live_preview.metrics[edited])
            self.assertIsNotNone(self.window.job)
            self.assertNotEqual(self.window.preview.canvas.image, first, "The edited frame must be shown.")
        finally:
            release.set()
            self.wait_idle()
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
