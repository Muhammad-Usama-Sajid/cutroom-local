"""Everyday timeline tools (owner request, 5 Nov 2026): lock / mute / hide / solo buttons
in each track header, a right-click menu on clips and empty space, and Zoom to Fit."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import MainWindow


class TimelineToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_timeline_tools_media_")
        cls.fixture = Path(cls.fixtures.name) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_timeline_tools_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1300, 860)
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        if self.window.job:
            self.window.job.cancel()
            deadline = time.monotonic() + 30
            while self.window.job and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(5)
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def add_clip(self):
        self.window.import_files([self.media])
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        return self.window.editor.project.clips[0].id

    def test_track_header_buttons_toggle_lock_mute_hide_and_solo(self):
        self.add_clip()
        timeline = self.window.timeline
        viewport = timeline.viewport()
        project = self.window.editor.project
        video = project.tracks[0]
        buttons = {name: rect for name, rect in timeline.header_buttons(video.id)}
        self.assertEqual(set(buttons), {"locked", "hidden"})
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=buttons["locked"].center().toPoint())
        self.app.processEvents()
        self.assertTrue(self.window.editor.project.track(video.id).locked)
        self.assertTrue(self.window.lock_box.isChecked(), "The toolbar box follows the header")
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=buttons["locked"].center().toPoint())
        self.app.processEvents()
        self.assertFalse(self.window.editor.project.track(video.id).locked)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=buttons["hidden"].center().toPoint())
        self.app.processEvents()
        self.assertTrue(self.window.editor.project.track(video.id).hidden)
        audio = next(track for track in project.tracks if track.kind == "Audio")
        audio_buttons = {name: rect for name, rect in timeline.header_buttons(audio.id)}
        self.assertEqual(set(audio_buttons), {"locked", "muted", "solo"})
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=audio_buttons["muted"].center().toPoint())
        self.app.processEvents()
        self.assertTrue(self.window.editor.project.track(audio.id).muted)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=audio_buttons["solo"].center().toPoint())
        self.app.processEvents()
        self.assertTrue(self.window.editor.project.track(audio.id).solo)
        # Clicking the track name makes it the target track for Add to Timeline.
        name_point = QPoint(20, round(audio_buttons["locked"].top()) - 20)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=name_point)
        self.app.processEvents()
        self.assertEqual(self.window.track_combo.currentData(), audio.id)
        self.window._error.assert_not_called()

    def test_right_click_menu_on_a_clip_and_on_empty_space(self):
        clip_id = self.add_clip()
        timeline = self.window.timeline

        def shown_titles():
            menu = self.window._context_menu
            self.assertTrue(menu.isVisible(), "The menu pops up without blocking")
            titles = [action.text() for action in menu.actions() if not action.isSeparator()]
            menu.close()
            return titles
        rect = timeline._clip_rect(self.window.editor.project.clip(clip_id))
        point = rect.center().toPoint()
        timeline.set_selected(None)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, timeline.viewport().mapToGlobal(point))
        QApplication.sendEvent(timeline.viewport(), event)
        self.app.processEvents()
        self.assertEqual(timeline.selected_clip_id, clip_id, "Right-click selects the clip first")
        titles = shown_titles()
        for expected in ("Split at Playhead", "Delete Clip", "Ripple Delete", "Enable / Disable Clip",
                         "Clip Speed...", "Freeze Frame at Playhead", "Mirror / Flip", "Nest Selected Layers...",
                         "Edit in Picture and Motion"):
            self.assertTrue(any(title.startswith(expected) for title in titles), (expected, titles))
        empty = QPoint(timeline.HEADER_WIDTH + 40, timeline.RULER_HEIGHT + 3 * timeline.TRACK_HEIGHT + 20)
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, empty, timeline.viewport().mapToGlobal(empty))
        QApplication.sendEvent(timeline.viewport(), event)
        self.app.processEvents()
        titles = shown_titles()
        self.assertTrue(any(title.startswith("Add Marker") for title in titles), titles)
        self.assertTrue(any(title.startswith("Zoom to Fit") for title in titles), titles)
        self.window.timeline.set_selected(clip_id)
        # The menu's Mirror / Flip entry adds the effect.
        self.window.flip_selected("horizontal")
        clip = self.window.editor.project.clip(clip_id)
        self.assertEqual([(e.kind, e.params["horizontal"]) for e in clip.effects], [("flip", True)])
        self.window.flip_selected("horizontal")  # Toggles off instead of stacking a second effect.
        clip = self.window.editor.project.clip(clip_id)
        self.assertEqual(clip.effects[0].params["horizontal"], False)
        self.window._error.assert_not_called()

    def test_zoom_to_fit_shows_the_whole_sequence(self):
        self.add_clip()
        timeline = self.window.timeline
        self.window._edit(lambda: self.window.editor.add_clip(self.window.editor.project.sources[0].id, "v1",
                                                               start_ms=60_000, in_ms=0, duration_ms=2000))
        timeline.set_zoom(300)
        self.assertGreater(timeline._x_for_time(62_000), timeline.viewport().width())
        timeline.zoom_to_fit()
        self.app.processEvents()
        self.assertLessEqual(timeline._x_for_time(62_000), timeline.viewport().width())
        self.assertGreaterEqual(timeline._x_for_time(62_000), timeline.viewport().width() * 0.6)
        self.assertLess(timeline.zoom(), 20, "About a minute fits: well under 20 px/s")
        slider = self.window.zoom_slider  # Logarithmic over 0.5-300 px/s: it follows the zoom.
        self.assertAlmostEqual(self.window._zoom_for_slider(slider.value()), timeline.zoom(),
                               delta=timeline.zoom() * 0.02)


if __name__ == "__main__":
    unittest.main()
