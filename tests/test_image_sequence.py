"""Transparent PNG sequence: one RGBA PNG per frame, alpha kept, folder made only on success,
existing folder refused, cancel leaves nothing, menu flow."""

import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QFileDialog

import media_engine as engine
from effects import Graphic
from image_sequence import export_png_sequence
from project import Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ImageSequenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 10
        self.editor = Editor(project)
        self.editor.add_graphic(Graphic(kind="rectangle", text="", x=16, y=8, width=32, height=20, color="#ff0000"),
                                "v1", 0, 1000, "Box")

    def tearDown(self):
        self.folder.cleanup()

    def test_frames_alpha_and_safety(self):
        folder = export_png_sequence(self.editor.project, self.root, "box")
        frames = sorted(folder.iterdir())
        self.assertEqual([f.name for f in frames[:2]], ["box_00001.png", "box_00002.png"])
        self.assertEqual(len(frames), 10, "1 s at 10 fps, nothing else in the folder")
        image = QImage(str(frames[4]))
        self.assertTrue(image.hasAlphaChannel())
        self.assertEqual(image.pixelColor(2, 2).alpha(), 0)
        inside = image.pixelColor(32, 18)
        self.assertEqual(inside.alpha(), 255)
        self.assertGreater(inside.red(), 245)
        with self.assertRaises(ValueError):
            export_png_sequence(self.editor.project, self.root, "box")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(engine.RenderCancelled):
            export_png_sequence(self.editor.project, self.root, "cancelled", cancel_event=cancel)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["box"], "Cancel leaves nothing behind")

    def test_menu_exports_into_a_new_folder(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QFileDialog)["getExistingDirectory"]  # As stored: put back unchanged
        try:
            window.editor = self.editor
            (self.root / "out").mkdir()
            QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: str(self.root / "out"))
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.export_png_sequence()
            (made,) = list((self.root / "out").iterdir())
            self.assertEqual(len(list(made.glob("*.png"))), 10)
            self.assertIn("10 transparent PNG frames", window.statusBar().currentMessage())
        finally:
            QFileDialog.getExistingDirectory = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
