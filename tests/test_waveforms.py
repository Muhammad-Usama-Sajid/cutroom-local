"""Clip waveforms: correct peaks, cached by file version, drawn, loaded off-thread."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
from waveforms import BUCKETS_PER_SECOND, cached_peaks, load_or_compute


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class WaveformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-waves-")
        cls.root = Path(cls.directory.name)
        cls.audio = cls.root / "tone then silence.wav"
        # 1 s loud tone followed by 1 s of silence.
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=300:duration=1",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-filter_complex",
                        "[1:a]atrim=duration=1[s];[0:a][s]concat=n=2:v=0:a=1,volume=0.8[a]", "-map", "[a]",
                        "-c:a", "pcm_s16le", str(cls.audio)], check=True, capture_output=True, timeout=60,
                       **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_peaks_follow_the_audio_and_are_cached_by_file_version(self):
        cache = self.root / "cache"
        before = self.audio.read_bytes()
        peaks = load_or_compute(cache, self.audio)
        self.assertAlmostEqual(len(peaks), 2 * BUCKETS_PER_SECOND, delta=3)
        # lavfi sine amplitude is 1/8; x volume 0.8 -> peak 0.1 of full scale -> 25.5/255.
        loud = sum(peaks[10:90]) / 80
        quiet = sum(peaks[110:190]) / 80
        self.assertLessEqual(abs(loud - 25.5), 2, loud)
        self.assertLess(quiet, 1)
        self.assertEqual(cached_peaks(cache, self.audio), peaks)
        with patch("waveforms.compute_peaks", side_effect=AssertionError("cached")):
            self.assertEqual(load_or_compute(cache, self.audio), peaks)
        self.assertEqual(self.audio.read_bytes(), before, "Source media is only read")
        time.sleep(.05)
        os.utime(self.audio, ns=(time.time_ns(), time.time_ns()))
        self.assertIsNone(cached_peaks(cache, self.audio), "A changed file needs new peaks")

    def test_window_loads_waveforms_in_background_and_timeline_paints_them(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = lambda *a: self.fail(a)
        try:
            window.show()
            window.import_files([self.audio])
            deadline = time.monotonic() + 30
            while window.job and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.005)
            source = window.editor.project.sources[0]
            track = next(t.id for t in window.editor.project.tracks if t.kind == "Audio")
            window._edit(lambda: window.editor.add_clip(source.id, track, 0, 0, 2000))
            deadline = time.monotonic() + 30
            while source.id not in window.timeline.waveforms and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.005)
            self.assertIn(source.id, window.timeline.waveforms)
            self.assertFalse(window.timeline.grab().isNull())
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
