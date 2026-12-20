"""Core Editor integration checks with disposable media and offscreen Qt."""

import hashlib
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

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox, QPushButton

from export_dialog import ExportDialog
from main_window import MainWindow
from media_engine import RenderCancelled, probe_media, render_project
from project import Project


class CoreUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixture_dir = tempfile.TemporaryDirectory(prefix="cutroom_core_media_")
        cls.fixtures = Path(cls.fixture_dir.name)
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            cls.fixture_dir.cleanup()
            raise unittest.SkipTest("The Core Editor integration checks require existing FFmpeg and ffprobe.")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        for name, color, frequency in (("first.mp4", "red", 440), ("second.mp4", "blue", 880)):
            subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                 f"color=c={color}:s=320x180:r=30:d=2", "-f", "lavfi", "-i",
                 f"sine=frequency={frequency}:sample_rate=48000:duration=2", "-c:v", "libx264",
                 "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                 str(cls.fixtures / name)],
                check=True, capture_output=True, timeout=30, creationflags=flags,
            )
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "sine=frequency=220:sample_rate=48000:duration=2", str(cls.fixtures / "voice.wav")],
            check=True, capture_output=True, timeout=30, creationflags=flags,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixture_dir.cleanup()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="cutroom_core_ui_")
        self.root = Path(self.temp_dir.name)
        (self.root / "first").mkdir()
        (self.root / "second").mkdir()
        self.first = self.root / "first" / "clip.mp4"
        self.second = self.root / "second" / "clip.mp4"
        self.audio = self.root / "voice.WAV"
        self.image = self.root / "caf\u00e9 \u753b\u50cf.png"
        shutil.copyfile(self.fixtures / "first.mp4", self.first)
        shutil.copyfile(self.fixtures / "second.mp4", self.second)
        shutil.copyfile(self.fixtures / "voice.wav", self.audio)
        image = QImage(32, 32, QImage.Format.Format_RGB32)
        image.fill(QColor("orange"))
        self.assertTrue(image.save(str(self.image)))
        self.windows = []
        self.window = self._new_window()
        self.dialog_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.dialog_patch.start()

    def _new_window(self):
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = unittest.mock.Mock()
        window.show()
        self.windows.append(window)
        self.app.processEvents()
        return window

    def tearDown(self):
        for window in reversed(self.windows):
            if window.job:
                window.job.cancel()
                self._wait_idle(window)
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
        self.app.processEvents()
        self.dialog_patch.stop()
        self.temp_dir.cleanup()

    def _wait_idle(self, window=None, timeout=30):
        window = window or self.window
        deadline = time.monotonic() + timeout
        while window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.app.processEvents()
        self.assertIsNone(window.job, "Background media job did not finish before the deadline.")

    def _import(self, paths):
        result = self.window.import_files(paths)
        self._wait_idle()
        self.window._error.assert_not_called()
        return result

    def _add_two_clips(self):
        self._import([self.first, self.second])
        for row in (0, 1):
            self.window.media_table.selectRow(row)
            QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.assertEqual(len(self.window.editor.project.clips), 2)
        self.window._error.assert_not_called()
        return list(self.window.editor.project.clips)

    def _button(self, text):
        return next(button for button in self.window.findChildren(QPushButton) if button.text() == text)

    def test_async_import_duplicate_names_tooltips_and_cancel(self):
        paths = [self.first, self.second, self.audio, self.image]
        hashes = {path: hashlib.sha256(path.read_bytes()).digest() for path in paths}
        self.window.import_files(paths)
        self.assertIsNotNone(self.window.job)
        self.assertFalse(self.window.import_button.isEnabled())
        self._wait_idle()
        self.assertTrue(self.window.import_button.isEnabled())
        self.assertEqual(self.window.media_table.rowCount(), 4)
        self.assertEqual([self.window.media_table.horizontalHeaderItem(i).text() for i in range(2)], ["Name", "Type"])
        self.assertEqual([self.window.media_table.item(row, 1).text() for row in range(4)], ["Video", "Video", "Audio", "Image"])
        self.assertEqual(self.window.media_table.item(0, 0).text(), self.window.media_table.item(1, 0).text())
        for row, path in enumerate(paths):
            for column in range(2):
                item = self.window.media_table.item(row, column)
                self.assertTrue(item.toolTip().startswith(str(path.resolve())))
                self.assertFalse(item.flags() & Qt.ItemFlag.ItemIsEditable)
        aliases = [self.first, str(self.first).upper(), self.first.parent / ".." / "first" / self.first.name]
        result = self.window.import_files(aliases)
        self.assertEqual(len(result.duplicates), 3)
        self.assertEqual(self.window.media_table.rowCount(), 4)
        before = self.window.editor.project.to_dict()
        with patch.object(QFileDialog, "getOpenFileNames", return_value=([], "")):
            QTest.mouseClick(self.window.import_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertEqual({path: hashlib.sha256(path.read_bytes()).digest() for path in paths}, hashes)

    def test_edit_controls_undo_save_and_reopen(self):
        first, second = self._add_two_clips()
        self.window.timeline.set_selected(first.id)
        with patch.object(self.window, "prepare_timeline"):
            self.window.playhead_spin.setValue(1.0)
        self.window.split_action.trigger()
        self.assertEqual(len(self.window.editor.project.clips), 3)
        self.window.undo_action.trigger()
        self.assertEqual(len(self.window.editor.project.clips), 2)
        self.window.redo_action.trigger()
        self.assertEqual(len(self.window.editor.project.clips), 3)
        self.window.undo_action.trigger()
        self.window.timeline.set_selected(first.id)
        self.window.in_spin.setValue(0.2)
        self.window.out_spin.setValue(1.5)
        QTest.mouseClick(self._button("Apply Trim"), Qt.MouseButton.LeftButton)
        self.assertEqual(self.window.editor.project.clip(first.id).duration_ms, 1_300)
        self.window.timeline.set_selected(second.id)
        QTest.mouseClick(self._button("Move Earlier"), Qt.MouseButton.LeftButton)
        ordered = sorted(self.window.editor.project.clips, key=lambda clip: clip.start_ms)
        self.assertEqual([clip.id for clip in ordered], [second.id, first.id])
        self.window.timeline.set_selected(first.id)
        self.window.start_spin.setValue(5.0)
        self.window.clip_track.setCurrentIndex(1)
        QTest.mouseClick(self._button("Apply Move"), Qt.MouseButton.LeftButton)
        moved = self.window.editor.project.clip(first.id)
        self.assertEqual((moved.start_ms, moved.track_id), (5_000, self.window.editor.project.tracks[1].id))
        self.window.undo_action.trigger()
        self.window._error.assert_not_called()
        saved_path = self.root / "manual.cutroom.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved_path), "")):
            self.assertTrue(self.window.save())
        expected = self.window.editor.project.to_dict()
        self.assertFalse(self.window.editor.dirty)
        self.window._last_export = (Project.from_dict(expected), self.root / "old-export.mp4", False)
        self.window.retry_button.show()
        self.window.new_action.trigger()
        self.assertEqual(self.window.media_table.rowCount(), 0)
        self.assertIsNone(self.window._last_export)
        self.assertFalse(self.window.retry_button.isVisible())
        self.window._last_export = (Project.from_dict(expected), self.root / "old-export.mp4", False)
        self.window.retry_button.show()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(saved_path), "")):
            self.window.open_action.trigger()
        self.assertEqual(self.window.editor.project.to_dict(), expected)
        self.assertEqual(self.window.media_table.rowCount(), 2)
        self.assertIsNone(self.window._last_export)
        self.assertFalse(self.window.retry_button.isVisible())
        duplicate = self.window.import_files([self.first])
        self.assertEqual(len(duplicate.duplicates), 1)
        self.assertEqual(len(self.window.editor.project.sources), 2)

    def test_autosave_recovery_restores_unsaved_copy_without_changing_manual_save(self):
        first, _second = self._add_two_clips()
        saved_path = self.root / "manual.cutroom.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(saved_path), "")):
            self.assertTrue(self.window.save())
        saved_bytes = saved_path.read_bytes()
        self.window.timeline.set_selected(first.id)
        self.window.in_spin.setValue(0.4)
        self.window.out_spin.setValue(1.6)
        self.window.trim_selected()
        expected = self.window.editor.project.to_dict()
        self.window.autosave_timer.timeout.emit()
        candidates = self.window.recovery.candidates()
        self.assertTrue(candidates)
        self.assertEqual(saved_path.read_bytes(), saved_bytes)
        self.window.editor.mark_saved()
        self.window.close()
        recovered = self._new_window()
        self.assertTrue(recovered.restore_snapshot(candidates[0].path))
        self.assertEqual(recovered.editor.project.to_dict(), expected)
        self.assertTrue(recovered.editor.dirty)
        self.assertIsNone(recovered.project_path)
        self.assertEqual(saved_path.read_bytes(), saved_bytes)
        self.assertIn("Recovered copy", recovered.last_save_label.text())

    def test_missing_placeholder_relink_preserves_clip_positions(self):
        self._add_two_clips()
        source_id = self.window.editor.project.sources[0].id
        before = [(clip.id, clip.start_ms, clip.in_ms, clip.duration_ms) for clip in self.window.editor.project.clips]
        self.window.preview.clear()
        # A paused-frame render may still be reading the file; Windows refuses to
        # rename an open file (WinError 32 seen once, 2026-11-05). Same checks after.
        self.assertTrue(self.window.live_preview.stop())
        # The waveform and thumbnail readers too (row 8: a bin click no longer loads the monitor, so the clips are
        # added sooner and these background reads can still hold the file).
        for _ in range(1000):
            if self.window._waveform_job is None and self.window._thumb_job is None:
                break
            QTest.qWait(10)
        self.app.processEvents()
        replacement = self.root / "moved.mp4"
        self.first.rename(replacement)
        self.window._refresh()
        self.assertIn("Missing media", self.window.media_table.item(0, 0).toolTip())
        self.assertIn(source_id, self.window.timeline._missing_sources)
        self.window.media_table.selectRow(0)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(replacement), "")):
            QTest.mouseClick(self.window.relink_button, Qt.MouseButton.LeftButton)
        self._wait_idle()
        self.window._error.assert_not_called()
        self.assertEqual(self.window.editor.project.source(source_id).path, str(replacement.resolve()))
        self.assertEqual([(clip.id, clip.start_ms, clip.in_ms, clip.duration_ms) for clip in self.window.editor.project.clips], before)
        self.assertNotIn("Missing media", self.window.media_table.item(0, 0).toolTip())
        self.assertNotIn(source_id, self.window.timeline._missing_sources)

    def test_damaged_import_does_not_reserve_duplicate_path(self):
        damaged = self.root / "damaged.mp4"
        damaged.write_bytes(b"invalid mp4 fixture")
        self.window.import_files([damaged])
        self._wait_idle()
        self.assertEqual(self.window.media_table.rowCount(), 0)
        self.assertFalse(self.window.media_bin.entries)
        self.assertIn("Files rejected: 1", self.window.statusBar().currentMessage())
        shutil.copyfile(self.first, damaged)
        self._import([damaged])
        self.assertEqual(self.window.media_table.rowCount(), 1)

    def test_preview_cancellation_releases_job_and_keeps_editable_project(self):
        self._add_two_clips()
        expected = self.window.editor.project.to_dict()

        def slow_render(_project, _destination, *, cancel_event, **_kwargs):
            if not cancel_event.wait(timeout=10):
                raise AssertionError("The UI did not deliver cancellation to its render worker.")
            raise RenderCancelled("Preview cancelled.")

        with patch("main_window.render_project", side_effect=slow_render):
            self.window.prepare_timeline()
            self.assertIsNotNone(self.window.job)
            self.assertFalse(self.window.import_button.isEnabled())
            self.assertFalse(self.window.quality_combo.isEnabled())
            QTest.mouseClick(self.window.cancel_button, Qt.MouseButton.LeftButton)
            self._wait_idle()
        self.assertEqual(self.window.editor.project.to_dict(), expected)
        self.assertTrue(self.window.import_button.isEnabled())
        self.assertTrue(self.window.quality_combo.isEnabled())
        self.assertFalse(self.window.cancel_button.isVisible())
        self.assertIn("cancelled", self.window.statusBar().currentMessage().lower())
        self.window._error.assert_not_called()

    def test_cancel_during_final_import_probe_does_not_commit_media(self):
        source = probe_media(self.first)
        entered, release = threading.Event(), threading.Event()

        def held_probe(*_args, **_kwargs):
            entered.set()
            if not release.wait(timeout=10):
                raise AssertionError("The test did not release the final probe.")
            return source

        with patch("main_window.probe_media", side_effect=held_probe):
            self.window.import_files([self.first])
            deadline = time.monotonic() + 5
            try:
                while not entered.is_set() and time.monotonic() < deadline:
                    self.app.processEvents()
                    QTest.qWait(5)
                self.assertTrue(entered.is_set())
                QTest.mouseClick(self.window.cancel_button, Qt.MouseButton.LeftButton)
            finally:
                release.set()
            self._wait_idle()
        self.assertEqual(self.window.media_table.rowCount(), 0)
        self.assertFalse(self.window.editor.project.sources)
        self.assertFalse(self.window.media_bin.entries)
        self.assertIn("cancelled", self.window.statusBar().currentMessage().lower())
        self._import([self.first])
        self.assertEqual(self.window.media_table.rowCount(), 1)

    def test_extensionless_collisions_and_retry_cannot_overwrite_new_source(self):
        self._add_two_clips()
        destination = self.root / "finished.mp4"
        shutil.copyfile(self.first, destination)
        original_output = destination.read_bytes()

        def no_suffix(dialog):
            # A suffix-less name is normalized to the established final path,
            # whose approval the user then declines.
            dialog.file_name.setText("finished")
            dialog.folder.setText(str(self.root))
            dialog.accept()
            return dialog.result()

        with patch.object(ExportDialog, "exec", new=no_suffix):
            # X9: the question offers Replace / Keep both / Cancel; Cancel keeps the existing file.
            with patch("export_dialog.ask_existing_output", return_value="cancel") as question:
                self.window.export_action.trigger()
        self.assertEqual(question.call_count, 1)
        self.assertEqual(question.call_args.args[1], destination.resolve())
        self.assertEqual(question.call_args.args[2].name, "finished (2).mp4")
        self.assertEqual(destination.read_bytes(), original_output)
        self.assertIsNone(self.window.job)
        self.assertIsNone(self.window._last_export)

        manual = self.root / "manual.cutroom.json"
        manual.write_bytes(b"an existing manual project must be preserved")
        manual_bytes = manual.read_bytes()
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(self.root / "manual"), "")):
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question:
                self.assertFalse(self.window.save())
        self.assertEqual(question.call_count, 1)
        self.assertEqual(manual.read_bytes(), manual_bytes)
        self.assertIsNone(self.window.project_path)

        snapshot = Project.from_dict(self.window.editor.project.to_dict())
        self.window._last_export = (snapshot, destination, True)
        self._import([destination])
        with patch("main_window.render_project") as renderer:
            self.window.retry_export()
        renderer.assert_not_called()
        self.assertIsNone(self.window.job)
        self.window._error.assert_called_once()
        self.assertIn("source or project", self.window._error.call_args.args[1])
        self.assertEqual(destination.read_bytes(), original_output)

    def test_real_timeline_preview_and_export_use_fixed_snapshot(self):
        first, second = self._add_two_clips()
        self.assertTrue(self.window._edit(lambda: self.window.editor.set_sequence_settings(width=320, height=180, fps=30)))
        for clip in (first, second):
            self.window.timeline.set_selected(clip.id)
            self.window.in_spin.setValue(0.25)
            self.window.out_spin.setValue(1.25)
            self.window.trim_selected()
        self.window.timeline.set_selected(second.id)
        self.window.start_spin.setValue(1.0)
        self.window.move_selected()
        self.assertEqual(self.window.editor.project.duration_ms, 2_000)
        self.window.quality_combo.setCurrentIndex(1)
        self.window.prepare_timeline()
        self.assertIsNotNone(self.window.job)
        self.assertFalse(self.window.quality_combo.isEnabled())
        self._wait_idle()
        self.window._error.assert_not_called()
        self.assertEqual(self.window._mode, "timeline")
        self.assertEqual(self.window._preview_revision, self.window.editor.revision)
        preview_path = Path(self.window.preview.player.source().toLocalFile())
        self.assertTrue(preview_path.is_file())
        preview_info = probe_media(preview_path)
        self.assertAlmostEqual(preview_info.duration_ms, 2_000, delta=100)

        output = self.root / "snapshot-export.mp4"
        release = threading.Event()

        def held_render(snapshot, destination, **kwargs):
            if not release.wait(timeout=10):
                raise AssertionError("The test did not release the snapshot render.")
            return render_project(snapshot, destination, **kwargs)

        with patch("main_window.render_project", side_effect=held_render):
            def accept_export(dialog):
                dialog.file_name.setText("snapshot-export.mp4")
                dialog.folder.setText(str(self.root))
                dialog.accept()
                return dialog.result()
            with patch.object(ExportDialog, "exec", new=accept_export):
                self.window.export_action.trigger()
            try:
                self.assertIsNotNone(self.window.job)
                self.window.timeline.set_selected(second.id)
                self.window.out_spin.setValue(0.85)
                self.window.trim_selected()
                self.assertEqual(self.window.editor.project.duration_ms, 1_600)
            finally:
                release.set()
            self._wait_idle()
        self.window._error.assert_not_called()
        self.assertTrue(output.is_file())
        export_info = probe_media(output)
        self.assertAlmostEqual(export_info.duration_ms, 2_000, delta=100)
        self.assertTrue(export_info.has_audio)
        # Export Media's starting size: the owner's decision 56 (14 Nov 2026) enlarges a sequence smaller than 1080p
        # to 1080p, keeping its shape (this 320 x 180 sequence exports at 1920 x 1080; before it, its own size).
        import export_defaults
        self.assertEqual(export_defaults.default_size(self.window.editor.project), (1920, 1080))
        self.assertEqual((export_info.width, export_info.height), (1920, 1080))


if __name__ == "__main__":
    unittest.main()
