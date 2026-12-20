"""Automatic preview proxies: heavy video gets a verified 540p proxy in the background
right after import (preference on by default, minimum height adjustable), the monitor
starts reading it, and nothing happens with the preference off."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from main_window import MainWindow
from preferences import Preferences
from proxies import ready_proxy


class AutoProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_auto_proxy_media_")
        cls.fixture = Path(cls.fixtures.name) / "heavy.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "2",
             "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:duration=1",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.fixture)],
            check=True, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_auto_proxy_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "heavy.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        self.modal_patch.stop()
        self.temporary.cleanup()

    def open_window(self, **preferences):
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = Mock()
        for name, value in preferences.items():
            setattr(window.preferences, name, value)
        window.show()
        self.app.processEvents()
        return window

    def close_window(self, window):
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def pump(self, condition, timeout=90):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        return condition()

    def test_heavy_video_gets_a_proxy_in_the_background_after_import(self):
        window = self.open_window(auto_proxy_min_height=720)
        try:
            window.import_files([self.media])
            self.pump(lambda: window.job is None, 60)
            source = window.editor.project.sources[0]
            folder = window.data_dir / "proxies"
            self.assertTrue(self.pump(lambda: ready_proxy(folder, source) is not None), "No proxy appeared")
            self.assertTrue(self.pump(lambda: window._proxy_job is None, 30))
            self.assertIn("proxy", window.statusBar().currentMessage().lower())
            self.assertIn("proxy", window.proxy_label.text().lower())
            # The preview now reads the proxy (export never does).
            previewed, count = window._preview_project(window.editor.project, counted=True)
            self.assertEqual(count, 1)
            self.assertEqual(Path(previewed.sources[0].path).parent, folder)
            self.assertEqual(window.editor.project.sources[0].path, str(self.media), "The project keeps the original")
            window._error.assert_not_called()
        finally:
            self.close_window(window)

    def test_preference_off_or_small_video_makes_nothing(self):
        window = self.open_window(auto_proxies=False, auto_proxy_min_height=720)
        try:
            window.import_files([self.media])
            self.pump(lambda: window.job is None, 60)
            self.pump(lambda: False, 2)
            self.assertIsNone(window._proxy_job)
            self.assertIsNone(ready_proxy(window.data_dir / "proxies", window.editor.project.sources[0]))
        finally:
            self.close_window(window)
        window = self.open_window(auto_proxies=True, auto_proxy_min_height=1440)  # 720p stays below the bar.
        try:
            window.import_files([self.media])
            self.pump(lambda: window.job is None, 60)
            self.pump(lambda: False, 2)
            self.assertIsNone(window._proxy_job)
            self.assertIsNone(ready_proxy(window.data_dir / "proxies", window.editor.project.sources[0]))
        finally:
            self.close_window(window)

    def test_preferences_round_trip(self):
        values = Preferences(auto_proxies=False, auto_proxy_min_height=1080).validated()
        self.assertEqual((values.auto_proxies, values.auto_proxy_min_height), (False, 1080))
        self.assertEqual(Preferences(auto_proxy_min_height=10).validated().auto_proxy_min_height, 1440)


if __name__ == "__main__":
    unittest.main()
