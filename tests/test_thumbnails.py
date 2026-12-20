"""Media Bin thumbnails: created off-thread, cached by file version, shown as icons."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
from thumbnails import WIDTH, cached_thumbnail, load_or_create


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ThumbnailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-thumbs-")
        cls.root = Path(cls.directory.name)
        cls.video = cls.root / "clip ü.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=320x180:r=30:d=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.video)], check=True, capture_output=True,
                       timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_created_cached_and_invalidated(self):
        source = engine.probe_media(self.video)
        before = self.video.read_bytes()
        path = load_or_create(self.root / "cache", source)
        image = QImage(str(path))
        self.assertEqual(image.width(), WIDTH)
        self.assertGreater(image.pixelColor(64, 36).red(), 200)
        with patch("thumbnails.subprocess.run", side_effect=AssertionError("cached")):
            self.assertEqual(load_or_create(self.root / "cache", source), path)
        self.assertEqual(self.video.read_bytes(), before, "Source is only read")
        time.sleep(.05)
        os.utime(self.video, ns=(time.time_ns(), time.time_ns()))
        self.assertIsNone(cached_thumbnail(self.root / "cache", self.video))
        audio = engine.probe_media(self.video)
        audio.media_type = "Audio"
        self.assertIsNone(load_or_create(self.root / "cache", audio))

    def test_window_shows_icon_after_background_load(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = lambda *a: self.fail(a)
        try:
            window.import_files([self.video])
            deadline = time.monotonic() + 30
            while (window.job or not window._thumbnails) and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.005)
            self.assertEqual(len(window._thumbnails), 1)
            self.assertFalse(window.media_table.item(0, 0).icon().isNull())
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
