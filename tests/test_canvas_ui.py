"""Canvas metadata, framing commands, and zoom independence in the real window.

Viewer zoom is display-only: Fit/Fill/Reset write project transform params,
while the zoom combo changes only the monitor's view of the sequence canvas.
"""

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
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import MainWindow
from project import Project


class CanvasUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_canvas_media_")
        cls.root = Path(cls.fixtures.name)
        cls.horizontal = cls._generate(ffmpeg, "horizontal.mp4", "color=c=blue:s=1920x1080:r=10:d=2")
        cls.square = cls._generate(ffmpeg, "square.mp4", "color=c=red:s=160x90:r=10:d=2")

    @classmethod
    def setUpClass_cleanup(cls):
        pass

    @classmethod
    def _generate(cls, ffmpeg, name, graph):
        destination = cls.root / name
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", graph,
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
             "-c:v", "libx264", "-threads", "1", "-crf", "12", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(destination)],
            check=True, capture_output=True, timeout=120,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return destination

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_canvas_win_")
        self.work = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.work / "appdata", offer_recovery=False)
        self.window.show()
        self.app.processEvents()
        self.window._error = Mock()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def add_clip(self, media, width, height, fps=10):
        self.window.editor.set_sequence_settings(width=width, height=height, fps=fps)
        self.window.import_files([media])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        clip_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(clip_id)
        self.app.processEvents()
        return clip_id

    def wait_idle(self):
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def test_vertical_canvas_metadata_fit_fill_reset_and_zoom_independence(self):
        clip_id = self.add_clip(self.horizontal, width=1080, height=1920)
        metadata = self.window.preview.metadata.text()
        self.assertIn("Canvas: 1080 x 1920", metadata)
        self.assertIn("Source: horizontal.mp4", metadata)
        self.assertIn("Clip Scale: 0.56 (Auto-fit)", metadata)
        self.assertIn("Fit: Auto", metadata)
        self.assertIn("Viewer Zoom:", metadata)

        # A (1920x1080 source) inside a (1080x1920 canvas) fits inside: the
        # drawn scale stays the auto-fit rate (0.5625 of source pixels).
        self.window.apply_clip_framing("fit")
        self.wait_idle()
        transform = self.window.editor.project.clip(clip_id).effects[-1]
        self.assertEqual(transform.kind, "transform")
        self.assertTrue(transform.enabled)
        self.assertEqual(transform.params["scale"], 1.0)
        self.assertIn("Clip Scale: 0.56 (Auto-fit)", self.window.preview.metadata.text())
        self.assertIn("Fit: Auto", self.window.preview.metadata.text())
        bounds = self.window.preview.canvas.bounds
        self.assertEqual(len(bounds), 4)
        self.assertAlmostEqual(bounds[0][0], 0.0, places=6)
        self.assertAlmostEqual(bounds[0][1], (1920 - 607.5) / 2, places=5)
        self.assertAlmostEqual(bounds[2][1] - bounds[0][1], 607.5, places=3)

        self.window.apply_clip_framing("fill")
        self.wait_idle()
        transform = self.window.editor.project.clip(clip_id).effects[-1]
        self.assertAlmostEqual(transform.params["scale"], 1.7777777777777777 / 0.5625, places=6)
        self.assertIn("Clip Scale: 1.78 (Manual)", self.window.preview.metadata.text())
        self.assertIn("Fit: Manual", self.window.preview.metadata.text())
        bounds = self.window.preview.canvas.bounds
        self.assertAlmostEqual(bounds[1][0] - bounds[0][0], 1080 * transform.params["scale"], places=2)
        self.assertAlmostEqual(bounds[2][1] - bounds[0][1], 1920, places=2)

        # Framing persists through save/reopen data.
        persisted = Project.from_dict(self.window.editor.project.to_dict())
        self.assertAlmostEqual(
            persisted.clip(clip_id).effects[-1].params["scale"],
            transform.params["scale"], places=6,
        )

        # Viewer zoom changes only the monitor view.
        zoom_index = self.window.preview.zoom_combo.findData(2.0)
        project_before = self.window.editor.project.to_dict()
        self.window.preview.zoom_combo.setCurrentIndex(zoom_index)
        self.app.processEvents()
        self.assertEqual(self.window.editor.project.to_dict(), project_before)
        self.assertEqual(
            [(round(x, 6), round(y, 6)) for x, y in self.window.preview.canvas.bounds],
            [(round(x, 6), round(y, 6)) for x, y in bounds],
        )
        self.assertTrue(self.window.preview.zoom_label.text())

        # Reset Transform restores defaults without removing the effect.
        self.window.apply_clip_framing("reset")
        self.wait_idle()
        transform = self.window.editor.project.clip(clip_id).effects[-1]
        self.assertEqual(transform.params["scale"], 1.0)
        self.assertEqual(transform.params["x"], 0.0)
        self.assertFalse(transform.keyframes)

        # Each framing command was exactly one undoable edit.
        self.window._edit(self.window.editor.undo)
        self.window._edit(self.window.editor.undo)
        transform = self.window.editor.project.clip(clip_id).effects[-1]
        self.assertEqual(transform.kind, "transform")
        self.assertEqual(transform.params["scale"], 1.0)  # fit step remains
        self.assertEqual(transform.params["x"], 0.0)  # reset step was reverted
        self.window._error.assert_not_called()

    def test_transform_bounds_follow_scale_and_rotation(self):
        clip_id = self.add_clip(self.square, width=160, height=90)
        project = self.window.editor.project
        self.assertTrue(self.window._edit(lambda: self.window.editor.add_effect(clip_id, "transform")))
        project = self.window.editor.project
        transform = project.clip(clip_id).effects[-1]
        self.window._edit(lambda: self.window.editor.update_effect(
            clip_id, transform.id, {"scale": 2.0, "rotation": 30.0},
        ))
        self.wait_idle()
        bounds = self.window.preview.canvas.bounds
        anchor = (160 * 0.5, 90 * 0.5)
        expected = 2.0 * ((anchor[0] ** 2 + anchor[1] ** 2) ** 0.5)
        for x, y in bounds:
            self.assertAlmostEqual(((x - anchor[0]) ** 2 + (y - anchor[1]) ** 2) ** 0.5, expected, places=4)
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
