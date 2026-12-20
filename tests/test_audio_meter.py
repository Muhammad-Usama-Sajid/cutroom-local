"""Audio level meter: measured per-50 ms L/R peaks of the playing file, shown at the player
position in the monitor; silent / no-audio files read at the floor; jobs stop on clear."""

import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
from audio_meter import FLOOR_DB, LevelMeter, levels
from preview_widget import PreviewWidget


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class AudioMeterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-meter-")
        cls.root = Path(cls.directory.name)
        # Left: -6 dBFS tone for 1 s then silence. Right: silence then -20 dBFS tone.
        left = "if(lt(t,1),0.5012*sin(2*PI*200*t),0)"
        right = "if(lt(t,1),0,0.1*sin(2*PI*200*t))"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=32x18:r=30:d=2",
                        "-f", "lavfi", "-i", f"aevalsrc='{left}|{right}':s=48000:d=2", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(cls.root / "stereo.mov")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=32x18:r=30:d=1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(cls.root / "mute.mp4")],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_measured_levels(self):
        data = levels(self.root / "stereo.mov")
        self.assertEqual(len(data), 40, "50 ms windows over 2 s")
        self.assertLessEqual(abs(data[5][0] - (-6.0)), 0.6, data[5])
        self.assertEqual(data[5][1], FLOOR_DB)
        self.assertEqual(data[30][0], FLOOR_DB)
        self.assertLessEqual(abs(data[30][1] - (-20.0)), 0.6, data[30])
        self.assertEqual(levels(self.root / "mute.mp4"), [], "No audio stream: no levels")
        meter = LevelMeter()
        meter.set_levels(data)
        meter.show_position(1520)
        self.assertEqual(meter.current, data[30])
        meter.show_position(99_999)
        self.assertEqual(meter.current, (FLOOR_DB, FLOOR_DB))
        image = meter.grab().toImage()
        self.assertFalse(image.isNull())

    def test_a_hidden_small_meter_measures_nothing(self):
        # Premiere's layout (1 Dec 2026) hides the monitor's small meter: loading a file reads no sound track for it.
        widget = PreviewWidget()
        try:
            widget.load(str(self.root / "stereo.mov"), "Source Preview - stereo")
            self.assertIsNone(widget._meter_job)
            self.assertEqual(widget.meter.data, [])
        finally:
            widget.clear()  # The player lets go of the file (the class removes it at the end).
            widget.close()
            widget.deleteLater()
            self.app.processEvents()

    def test_monitor_measures_loaded_file_and_follows_position(self):
        widget = PreviewWidget()
        widget.measure_levels = True  # The small meter in use (it is hidden in Premiere's layout).
        try:
            widget.load(str(self.root / "stereo.mov"), "Source Preview - stereo")
            deadline = time.monotonic() + 20
            while not widget.meter.data and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.02)
            self.assertEqual(len(widget.meter.data), 40)
            widget._position_changed(250)
            left, right = widget.meter.current
            self.assertLessEqual(abs(left + 6), 0.6)
            self.assertEqual(right, FLOOR_DB)
            widget.clear()
            self.assertEqual(widget.meter.data, [])
            self.assertIsNone(widget._meter_job)
        finally:
            widget.stop_meter()
            widget.close()
            widget.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
