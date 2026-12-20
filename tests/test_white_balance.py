"""White Balance: per-channel gains (exact lutrgb, native live), the gains computed from a
picked neutral turn that colour grey, and the monitor eyedropper sets them in one undo."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from effects import EFFECT_SPECS, Effect, white_balance_from_neutral
import media_engine as engine
from project import Clip, Editor, Project
from render_ranges import SPATIAL_EFFECTS

TINT = (200, 150, 100)  # A warm cast: the neutral gains are 0.75 / 1.0 / 1.5.


def make_fixture(path):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0xC89664:s=160x90:r=10:d=1",
                    "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv444p", str(path)],
                   check=True, capture_output=True, timeout=60, **engine._process_options())


def pixel(path, x, y):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    value = image.pixel(x, y)
    return (value >> 16) & 255, (value >> 8) & 255, value & 255


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class WhiteBalanceEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-wb-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "warm.mp4"
        make_fixture(cls.source)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_gains_from_a_neutral_and_the_rendered_grey(self):
        self.assertIn("white_balance", SPATIAL_EFFECTS)
        self.assertEqual(EFFECT_SPECS["white_balance"]["defaults"], {"red": 1.0, "green": 1.0, "blue": 1.0})
        gains = white_balance_from_neutral(TINT)
        self.assertEqual(gains, {"red": 0.75, "green": 1.0, "blue": 1.5})
        # Picking again on the corrected (now grey) picture changes nothing; clamped at the ranges.
        self.assertEqual(white_balance_from_neutral((150, 150, 150), gains), gains)
        self.assertEqual(white_balance_from_neutral((255, 10, 10))["green"], 4.0)
        project = Project.new()
        project.width, project.height, project.fps = 160, 90, 10
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.source))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        warm = pixel(engine.render_frame(editor.project, 300, self.root / "warm.png", overwrite=True), 80, 45)
        for channel, expected in zip(warm, TINT):
            self.assertLessEqual(abs(channel - expected), 1, warm)  # YUV round trip
        editor.apply_effect_preset(clip_id, "white_balance", gains, {})
        clip = editor.project.clips[0]
        filters = engine._effect_filters(clip.effects[0], clip, editor.project, 160, 90)
        self.assertEqual(filters, ["lutrgb=r='clip(val*0.75,0,255)':g='clip(val*1,0,255)':b='clip(val*1.5,0,255)'"])
        with engine.fast_effects():
            self.assertEqual(engine._effect_filters(clip.effects[0], clip, editor.project, 160, 90), filters, "Native already")
        neutral = pixel(engine.render_frame(editor.project, 300, self.root / "neutral.png", overwrite=True), 80, 45)
        for channel in neutral:
            self.assertLessEqual(abs(channel - 150), 1, neutral)
        self.assertEqual(engine._effect_filters(Effect("e", "white_balance", params={}), clip, editor.project, 160, 90), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class WhiteBalanceEyedropperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_wb_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "warm.mp4"
        make_fixture(cls.fixture)

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_wb_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "warm.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.resize(1400, 900)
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
            self.pump(lambda: self.window.job is None, 30)
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def pump(self, condition, timeout=30):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.004)
        self.app.processEvents()
        return condition()

    def wait_frame(self):
        preview = self.window.live_preview
        self.assertTrue(self.pump(lambda: not (preview.job or preview.pending is not None or preview.timer.isActive())
                                  and not self.window.preview.canvas.image.isNull()), "No paused frame appeared")

    def test_pick_a_neutral_sets_the_gains_in_one_undo(self):
        self.window.import_files([self.media])
        self.pump(lambda: self.window.job is None)
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        clip_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(clip_id)
        self.window._seek_timeline(300)
        self.window._edit(lambda: self.window.editor.add_effect(clip_id, "white_balance"))
        self.window.effects_panel.stack.setCurrentRow(0)
        self.app.processEvents()
        self.assertTrue(self.window.effects_panel.pick_button.isVisibleTo(self.window.effects_panel))
        self.wait_frame()
        effect_id = self.window.editor.project.clip(clip_id).effects[0].id
        history = self.window.editor.history()[1]
        viewport = self.window.preview.canvas.viewport()
        centre = self.window.preview.canvas._point(80, 45)
        tools = self.window.canvas_tools
        # Escape cancels a pick without a change.
        before = self.window.editor.project.to_dict()
        self.window.pick_white_balance(clip_id, effect_id)
        self.assertTrue(tools.picking)
        QTest.keyClick(viewport, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(tools.picking)
        self.assertEqual(self.window.editor.project.to_dict(), before)
        # A click on the warm picture makes that spot grey.
        self.window.pick_white_balance(clip_id, effect_id)
        self.assertTrue(tools.picking)
        sample = tools.sample_colour(centre)
        for channel, expected in zip(sample, TINT):
            self.assertLessEqual(abs(channel - expected), 3, sample)
        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=centre.toPoint())
        self.app.processEvents()
        self.assertFalse(tools.picking)
        params = self.window.editor.project.clip(clip_id).effects[0].params
        for name, expected in (("red", 0.75), ("green", 1.0), ("blue", 1.5)):
            self.assertLessEqual(abs(params[name] - expected), 0.05, params)
        self.assertEqual(self.window.editor.history()[1], history + 1, "One undo")
        self.assertIn("Neutral picked", self.window.statusBar().currentMessage())
        self.assertIsNone(tools.sample_colour(QPointF(-50, -50)), "Off the picture samples nothing")
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
