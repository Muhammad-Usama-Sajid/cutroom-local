"""Object Mask in the window: the monitor's click-to-seed mode hands a click or a dragged box over in canvas
fractions (Esc cancels); Picture and Motion > Mask an Object follows the object in a background job and attaches the
mask and Blur Object in one undo; Add a Point keeps the first seed and adds the new one; a clip with no object mask
is refused in plain words."""

import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import object_mask
import subject_isolation
from tests.test_object_mask import FPS, H, SIDE, W, make_fixture, square_at


@unittest.skipUnless(shutil.which("ffmpeg") and object_mask.available(), "FFmpeg and OpenCV needed")
class ObjectMaskWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-object-window-")
        cls.root = Path(cls.directory.name)
        cls.media = cls.root / "square.mp4"
        make_fixture(cls.media)
        cls.saved_mask_dir = subject_isolation.MASK_DIR

    @classmethod
    def tearDownClass(cls):
        subject_isolation.MASK_DIR = cls.saved_mask_dir
        cls.directory.cleanup()

    def test_the_monitor_hands_over_a_click_a_box_and_escape(self):
        from canvas_view import CanvasView
        canvas = CanvasView()
        canvas.resize(500, 340)
        canvas.set_context(W, H, mode="timeline")
        canvas.show()
        self.app.processEvents()
        self.assertFalse(canvas.start_seed_pick(lambda click: None), "No picture: no pick")
        canvas.set_image(QImage(W, H, QImage.Format.Format_RGB32))
        got = []
        self.assertTrue(canvas.start_seed_pick(got.append))
        rect = canvas.canvas_rect()
        target = rect.topLeft() + (rect.bottomRight() - rect.topLeft()) * 0.25
        QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(round(target.x()), round(target.y())))
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], "point")
        self.assertAlmostEqual(got[0][1], 0.25, delta=0.02)
        self.assertAlmostEqual(got[0][2], 0.25, delta=0.02)
        self.assertFalse(canvas.seed_picking, "One click ends the mode")
        canvas.start_seed_pick(got.append)
        start = rect.topLeft() + (rect.bottomRight() - rect.topLeft()) * 0.1
        end = rect.topLeft() + (rect.bottomRight() - rect.topLeft()) * 0.5
        QTest.mousePress(canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(round(start.x()), round(start.y())))
        QTest.mouseMove(canvas.viewport(), QPoint(round(end.x()), round(end.y())))
        QTest.mouseRelease(canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(round(end.x()), round(end.y())))
        self.assertEqual(got[1][0], "box")
        for value, expected in zip(got[1][1:], (0.1, 0.1, 0.4, 0.4)):
            self.assertAlmostEqual(value, expected, delta=0.02)
        canvas.start_seed_pick(got.append)
        QTest.keyClick(canvas.viewport(), Qt.Key.Key_Escape)
        self.assertFalse(canvas.seed_picking)
        QTest.mouseClick(canvas.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(round(target.x()), round(target.y())))
        self.assertEqual(len(got), 2, "After Esc a click hands nothing over")
        canvas.close()

    def wait(self, window, seconds=90):
        deadline = time.monotonic() + seconds
        while window.job and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def test_mask_an_object_and_add_a_point(self):
        import effects_panel
        from main_window import MainWindow
        # The effects panel names every effect it lists; its two new names wait for the panel's owner (C21), so the
        # test gives them here.
        names = {"blur_object": "Blur Object (inside the mask)", "recolour_object": "Recolour Object (inside the mask)"}
        missing = {kind: label for kind, label in names.items() if kind not in effects_panel.EFFECT_NAMES}
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        named = patch.dict(effects_panel.EFFECT_NAMES, missing)
        named.start()
        try:
            subject_isolation.MASK_DIR = self.root / "masks"
            window.editor.set_sequence_settings(width=W, height=H, fps=FPS)
            window.editor.mark_saved()
            window.import_files([self.media])
            self.wait(window, 30)
            source_id = window.editor.project.sources[0].id
            clip_id = window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=2000)
            window._refresh()
            window.timeline.set_selected(clip_id)
            window._mode, window._playhead_ms = "timeline", 0
            messages = []
            window.statusBar().messageChanged.connect(messages.append)
            # Add a Point before any object mask: refused in plain words, nothing changes.
            window.mask_object_dialog(clip_id, add_point=True)
            self.assertIn("no object mask yet", messages[-1])
            revision = window.editor.revision
            x, y = square_at(0)
            window.mask_object_dialog(clip_id, seed=("point", (x + 24) / W, (y + 24) / H))
            self.wait(window)
            clip = window.editor.project.clip(clip_id)
            self.assertTrue(clip.subject_mask, messages)
            self.assertEqual([effect.kind for effect in clip.effects], ["blur_object"])
            self.assertEqual(len(object_mask.meta(clip.subject_mask)["seeds"]), 1)
            self.assertTrue(any("Object masked" in message for message in messages), messages)
            # Add a Point at 1 s: the first seed stays, the new one is added, the effect is kept.
            window._playhead_ms = 1000
            x, y = square_at(15)
            window.mask_object_dialog(clip_id, add_point=True, seed=("box", (x - 6) / W, (y - 6) / H,
                                                                    (SIDE + 12) / W, (SIDE + 12) / H))
            self.wait(window)
            clip = window.editor.project.clip(clip_id)
            seeds = object_mask.meta(clip.subject_mask)["seeds"]
            self.assertEqual([seed["time_ms"] for seed in seeds], [0, 1000])
            self.assertIn("box", seeds[1])
            self.assertEqual([effect.kind for effect in clip.effects], ["blur_object"])
            # Each is one undo.
            window.editor.undo()
            self.assertEqual(len(object_mask.meta(window.editor.project.clip(clip_id).subject_mask)["seeds"]), 1)
            window.editor.undo()
            clip = window.editor.project.clip(clip_id)
            self.assertEqual((clip.subject_mask, clip.effects), ({}, []))
            self.assertEqual(window.editor.revision != revision, True)
        finally:
            named.stop()
            window.live_preview.stop()
            window.live_playback.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
