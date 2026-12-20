"""Direct manipulation on the monitor (canvas_tools.py) inside the real window.

Dragging the picture moves it, corner handles scale, the top handle rotates,
crop handles change the kept rectangle, a text box is dragged / resized and
double-clicked to edit. Every gesture previews through the scratch path and
commits exactly one undo step; Escape cancels without a change; nothing is
offered when the playhead is outside the clip."""

import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from effects import Graphic
from main_window import MainWindow


class CanvasToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_canvas_tools_media_")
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
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_canvas_tools_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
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

    def add_clip(self):
        self.window.import_files([self.media])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        clip_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(clip_id)
        self.window._seek_timeline(300)
        self.app.processEvents()
        return clip_id

    @property
    def tools(self):
        return self.window.canvas_tools

    @property
    def viewport(self):
        return self.window.preview.canvas.viewport()

    def handle(self, name):
        return next(point for handle, point in self.tools._handles if handle == name)

    def centre(self):
        outline = self.tools._outline
        return QPointF(sum(p.x() for p in outline) / 4, sum(p.y() for p in outline) / 4)

    def move_to(self, point, *, pressed=True):
        buttons = Qt.MouseButton.LeftButton if pressed else Qt.MouseButton.NoButton
        event = QMouseEvent(QEvent.Type.MouseMove, point, self.viewport.mapToGlobal(point.toPoint()),
                            Qt.MouseButton.NoButton, buttons, Qt.KeyboardModifier.NoModifier)
        QApplication.sendEvent(self.viewport, event)
        self.app.processEvents()

    def drag(self, start, end, *, release=True, steps=4):
        QTest.mousePress(self.viewport, Qt.MouseButton.LeftButton, pos=start.toPoint())
        for step in range(1, steps + 1):
            point = QPointF(start.x() + (end.x() - start.x()) * step / steps, start.y() + (end.y() - start.y()) * step / steps)
            self.move_to(point)
        QTest.qWait(80)  # Let the throttled preview fire.
        self.app.processEvents()
        if release:
            QTest.mouseRelease(self.viewport, Qt.MouseButton.LeftButton, pos=end.toPoint())
            self.app.processEvents()

    def transform(self, clip_id):
        clip = self.window.editor.project.clip(clip_id)
        return next((e for e in clip.effects if e.kind == "transform"), None)

    def test_move_scale_rotate_commit_one_undo_each_and_preview_while_dragging(self):
        clip_id = self.add_clip()
        self.assertEqual(self.tools.tool, "transform")
        self.assertTrue(self.tools._outline)
        scale = self.window.preview.canvas._scale
        history = self.window.editor.history()[1]
        start = self.centre()
        self.drag(start, QPointF(start.x() + 30, start.y() + 12))
        effect = self.transform(clip_id)
        self.assertIsNotNone(effect, "Dragging creates the Transform effect")
        self.assertAlmostEqual(effect.params["x"], 30 / scale, delta=0.6)
        self.assertAlmostEqual(effect.params["y"], 12 / scale, delta=0.6)
        self.assertEqual(self.window.editor.history()[1], history + 1, "One undo step for the whole drag")
        self.assertTrue(self.previews, "The picture updated while dragging")
        # Scale from the bottom-right corner, away from the anchor.
        anchor = self.tools._anchor_view
        corner = self.handle("se")
        far = QPointF(anchor.x() + (corner.x() - anchor.x()) * 1.5, anchor.y() + (corner.y() - anchor.y()) * 1.5)
        self.drag(corner, far)
        effect = self.transform(clip_id)
        self.assertAlmostEqual(effect.params["scale"], 1.5, delta=0.05)
        self.assertEqual(self.window.editor.history()[1], history + 2)
        # Rotate a quarter turn clockwise around the anchor.
        anchor = self.tools._anchor_view
        handle = self.handle("rotate")
        radius = math.hypot(handle.x() - anchor.x(), handle.y() - anchor.y())
        self.drag(handle, QPointF(anchor.x() + radius, anchor.y()))
        effect = self.transform(clip_id)
        self.assertAlmostEqual(effect.params["rotation"], 90.0, delta=2.0)
        self.assertEqual(self.window.editor.history()[1], history + 3)
        self.window.editor.undo()
        self.window.editor.undo()
        self.window.editor.undo()
        self.window._refresh()
        self.assertIsNone(self.transform(clip_id), "Three undos remove everything the gestures did")

    def test_escape_cancels_and_outside_the_clip_offers_nothing(self):
        clip_id = self.add_clip()
        before = self.window.editor.project.to_dict()
        start = self.centre()
        self.drag(start, QPointF(start.x() + 25, start.y()), release=False)
        self.assertTrue(self.previews)
        QTest.keyClick(self.viewport, Qt.Key.Key_Escape)
        QTest.mouseRelease(self.viewport, Qt.MouseButton.LeftButton, pos=QPoint(round(start.x() + 25), round(start.y())))
        self.app.processEvents()
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertIsNone(self.transform(clip_id))
        self.window._seek_timeline(1500)  # Past the clip's end.
        self.assertEqual(self.tools.tool, "")
        self.assertEqual(self.tools._handles, [])

    def test_crop_handles_follow_the_selected_crop_effect(self):
        clip_id = self.add_clip()
        self.window._edit(lambda: self.window.editor.add_effect(clip_id, "crop"))
        self.window.effects_panel.stack.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(self.tools.tool, "crop")
        scale = self.window.preview.canvas._scale
        west = self.handle("w")
        self.drag(west, QPointF(west.x() + 16, west.y()))
        crop = self.window.editor.project.clip(clip_id).effects[0]
        self.assertAlmostEqual(crop.params["left"], 16 / scale / 160, delta=0.01)
        self.assertEqual(crop.params.get("right", 0.0), 0.0)
        south_east = self.handle("se")
        self.drag(south_east, QPointF(south_east.x() - 8, south_east.y() - 9))
        crop = self.window.editor.project.clip(clip_id).effects[0]
        self.assertAlmostEqual(crop.params["right"], 8 / scale / 160, delta=0.01)
        self.assertAlmostEqual(crop.params["bottom"], 9 / scale / 90, delta=0.01)

    def test_corner_pin_handles_move_one_corner_or_all_four(self):
        clip_id = self.add_clip()
        self.window._edit(lambda: self.window.editor.add_effect(clip_id, "corner_pin"))
        self.window.effects_panel.stack.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(self.tools.tool, "corner_pin")
        self.assertEqual({name for name, _point in self.tools._handles}, {"nw", "ne", "se", "sw"})
        scale = self.window.preview.canvas._scale
        history = self.window.editor.history()[1]
        north_west = self.handle("nw")
        self.drag(north_west, QPointF(north_west.x() + 16, north_west.y() + 8))
        pin = self.window.editor.project.clip(clip_id).effects[0]
        self.assertAlmostEqual(pin.params["x0"], 16 / scale / 160, delta=0.01)
        self.assertAlmostEqual(pin.params["y0"], 8 / scale / 90, delta=0.01)
        self.assertEqual(pin.params.get("x1", 1.0), 1.0, "Only the dragged corner moved")
        self.assertEqual(self.window.editor.history()[1], history + 1)
        start = self.centre()
        self.drag(start, QPointF(start.x() + 10, start.y() + 5))
        pin = self.window.editor.project.clip(clip_id).effects[0]
        self.assertAlmostEqual(pin.params["x1"], 1 + 10 / scale / 160, delta=0.01)
        self.assertAlmostEqual(pin.params["y2"], 1 + 5 / scale / 90, delta=0.01)
        self.assertAlmostEqual(pin.params["x0"], (16 + 10) / scale / 160, delta=0.01)
        self.assertEqual(self.window.editor.history()[1], history + 2)
        self.assertTrue(self.previews, "The pinned picture updated while dragging")

    def test_text_box_moves_resizes_and_double_click_edits(self):
        self.add_clip()
        self.window._edit(lambda: self.window.editor.add_graphic(
            Graphic(text="Hi", x=20, y=10, width=80, height=40, font_size=20), "v2", 0, 1000))
        text_clip = self.window.editor.project.clips[-1]
        self.window.timeline.set_selected(text_clip.id)
        self.window._seek_timeline(300)
        self.app.processEvents()
        self.assertEqual(self.tools.tool, "graphic")
        scale = self.window.preview.canvas._scale
        start = self.centre()
        self.drag(start, QPointF(start.x() + 10, start.y() + 20))
        graphic = self.window.editor.project.source(self.window.editor.project.clip(text_clip.id).source_id).graphic
        self.assertAlmostEqual(graphic.x, 20 + 10 / scale, delta=0.6)
        self.assertAlmostEqual(graphic.y, 10 + 20 / scale, delta=0.6)
        self.assertEqual((graphic.width, graphic.height), (80, 40))
        corner = self.handle("se")
        self.drag(corner, QPointF(corner.x() + 12, corner.y() + 6))
        graphic = self.window.editor.project.source(self.window.editor.project.clip(text_clip.id).source_id).graphic
        self.assertAlmostEqual(graphic.width, 80 + 12 / scale, delta=0.6)
        self.assertAlmostEqual(graphic.height, 40 + 6 / scale, delta=0.6)
        with patch.object(self.window, "edit_graphic") as edit:
            QTest.mouseDClick(self.viewport, Qt.MouseButton.LeftButton, pos=self.centre().toPoint())
            self.app.processEvents()
            edit.assert_called_once_with(text_clip.id)
        # With the Transform effect selected in the panel, the same box moves through Transform instead.
        self.window._edit(lambda: self.window.editor.add_effect(text_clip.id, "transform"))
        self.window.effects_panel.stack.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(self.tools.tool, "transform")


if __name__ == "__main__":
    unittest.main()
