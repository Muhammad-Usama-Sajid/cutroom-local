"""Titles and shapes edited live in the Picture and Motion panel (graphic_panel.py).

Every control applies as it changes (one undo step per change, slider drags
preview and commit on release), the monitor double-click lands in the panel
instead of a dialog, and every numeric effect property now has a slider."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QColorDialog, QMessageBox

from effects import Graphic
from effects_panel import GraphicDialog
from main_window import MainWindow


class GraphicPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_graphic_panel_media_")
        cls.fixture = Path(cls.fixtures.name) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=1",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_graphic_panel_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.previews = []
        original = self.window._preview_edit
        self.window._preview_edit = lambda operation: (self.previews.append(operation), original(operation))

    def tearDown(self):
        self.window.live_playback.stop()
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
        self.assertIsNone(self.window.job)

    def settle(self, ms=500):
        QTest.qWait(ms)
        self.app.processEvents()

    def add_title(self):
        self.window.import_files([self.media])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.window._edit(lambda: self.window.editor.add_graphic(
            Graphic(text="Hi", x=20, y=10, width=80, height=40, font_size=20), "v2", 0, 1000))
        clip_id = self.window.editor.project.clips[-1].id
        self.window.timeline.set_selected(clip_id)
        self.window.left_tabs.setCurrentIndex(1)
        self.window._seek_timeline(300)
        self.app.processEvents()
        return clip_id

    def graphic(self, clip_id):
        project = self.window.editor.project
        return project.source(project.clip(clip_id).source_id).graphic

    def test_panel_edits_text_properties_live_with_one_undo_each(self):
        clip_id = self.add_title()
        panel = self.window.effects_panel.graphic_panel
        self.assertTrue(panel.isVisible())
        history = self.window.editor.history()[1]
        panel.spins["font_size"].setValue(30)
        self.settle()
        self.assertEqual(self.graphic(clip_id).font_size, 30)
        self.assertEqual(self.window.editor.history()[1], history + 1)
        panel.text.setPlainText("Changed title")
        self.settle(700)
        self.assertEqual(self.graphic(clip_id).text, "Changed title")
        panel.checks["bold"].setChecked(True)
        self.settle()
        self.assertTrue(self.graphic(clip_id).bold)
        with patch.object(QColorDialog, "getColor", return_value=QColor("#00ff00")):
            QTest.mouseClick(panel.colour_buttons["color"], Qt.MouseButton.LeftButton)
        self.settle()
        self.assertEqual(self.graphic(clip_id).color, "#00ff00")
        self.assertEqual(panel.colour_buttons["color"].text(), "#00ff00")
        # A slider drag previews while moving and commits once on release.
        self.previews.clear()
        history = self.window.editor.history()[1]
        slider = panel.sliders["x"]
        slider.sliderPressed.emit()
        for position in (300, 400, 500):
            slider.setValue(position)
            self.settle(90)
        self.assertTrue(self.previews, "Slider drags preview the title moving")
        self.assertEqual(self.window.editor.history()[1], history, "Nothing committed while dragging")
        slider.sliderReleased.emit()
        self.settle()
        self.assertEqual(self.window.editor.history()[1], history + 1)
        self.assertAlmostEqual(self.graphic(clip_id).x, 80, delta=1)  # 50 % of a 160 px wide sequence.
        self.window.editor.undo()
        self.window._refresh()
        self.assertEqual(self.graphic(clip_id).x, 20)
        self.assertEqual(panel.spins["x"].value(), 20, "The panel follows undo")
        self.window._error.assert_not_called()

    def test_double_click_on_the_monitor_edits_in_the_panel_not_a_dialog(self):
        clip_id = self.add_title()
        self.window.left_tabs.setCurrentIndex(0)
        with patch.object(GraphicDialog, "exec", side_effect=AssertionError("a dialog opened")):
            self.window.edit_graphic(clip_id)
            self.app.processEvents()
        self.assertEqual(self.window.left_tabs.currentIndex(), 1)
        self.assertTrue(self.window.effects_panel.graphic_panel.isVisible())
        self.assertIn("Picture and Motion", self.window.statusBar().currentMessage())
        # Shapes: the fill toggle shows, the text controls hide.
        self.window._edit(lambda: self.window.editor.add_graphic(
            Graphic(kind="rectangle", text="", x=0, y=0, width=50, height=30, color="#3366ff"), "v2", 1000, 500))
        shape_id = self.window.editor.project.clips[-1].id
        self.window.timeline.set_selected(shape_id)
        self.window._seek_timeline(1200)
        self.app.processEvents()
        panel = self.window.effects_panel.graphic_panel
        self.assertTrue(panel.fill_enabled.isVisible())
        self.assertFalse(panel.text.isVisible())
        panel.fill_enabled.setChecked(False)
        self.settle()
        self.assertFalse(self.graphic(shape_id).fill_enabled)

    def test_every_numeric_effect_property_has_a_slider(self):
        clip_id = self.add_title()
        video_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(video_id)
        self.window._edit(lambda: self.window.editor.add_effect(video_id, "crop"))
        self.window._edit(lambda: self.window.editor.add_effect(video_id, "transform"))
        panel = self.window.effects_panel
        panel.stack.setCurrentRow(0)
        self.app.processEvents()
        self.assertIn("left", panel.sliders)
        panel.stack.setCurrentRow(1)
        self.app.processEvents()
        self.assertEqual(panel._slider_ranges["x"], (-160.0, 160.0))
        self.assertIn("anchor_x", panel.sliders)
        panel.sliders["x"].setValue(750)  # 25 % to the right of centre.
        self.settle()
        transform = self.window.editor.project.clip(video_id).effects[1]
        self.assertAlmostEqual(transform.params["x"], 80, delta=1)
        self.assertEqual(clip_id, self.window.editor.project.clips[1].id)


if __name__ == "__main__":
    unittest.main()
