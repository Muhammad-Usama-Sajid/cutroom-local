"""Preferences and optional verified GPU encoding for preview preparation.

Export stays on software libx264 unless explicitly enabled; effects always run
on the shared CPU graph. A hardware path is only used after an operation test
on this machine; these tests skip the hardware comparison when none works.
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import hardware
import media_engine as engine
from preferences import Preferences, load_preferences, save_preferences
from project import Clip, Project
from render_ranges import FrameRange, prepare_range


def ffmpeg_ok():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


class PreferencesTests(unittest.TestCase):
    def test_roundtrip_validation_and_damaged_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preferences.json"
            self.assertEqual(load_preferences(path), Preferences())
            custom = Preferences(gpu_mode="off", use_gpu_for_export=True, background_workers=6,
                                 interactive_workers=2, low_priority_background=False,
                                 default_preview_quality="720p", paused_cache_mb=512, playback_cache_mb=2048)
            save_preferences(path, custom)
            self.assertEqual(load_preferences(path), custom)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["values"].update(gpu_mode="turbo", background_workers=99, use_gpu_for_export="yes",
                                  default_preview_quality="8K", unknown="ignored")
            path.write_text(json.dumps(data), encoding="utf-8")
            loaded = load_preferences(path)
            self.assertEqual((loaded.gpu_mode, loaded.background_workers, loaded.use_gpu_for_export,
                              loaded.default_preview_quality), ("auto", 0, False, "Auto (540p)"))
            path.write_text("{ damaged", encoding="utf-8")
            self.assertEqual(load_preferences(path), Preferences())

    def test_ai_models_on_the_cpu_only_is_one_saved_switch(self):
        self.assertFalse(Preferences().ai_cpu_only, "The graphics card is used where it works")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "preferences.json"
            save_preferences(path, Preferences(ai_cpu_only=True))
            self.assertTrue(load_preferences(path).ai_cpu_only)
            data = json.loads(path.read_text(encoding="utf-8"))
            data["values"]["ai_cpu_only"] = "yes"
            path.write_text(json.dumps(data), encoding="utf-8")
            self.assertFalse(load_preferences(path).ai_cpu_only, "A damaged value falls back to the default")

    def test_off_mode_never_probes_hardware(self):
        with patch("hardware.probe", side_effect=AssertionError("must not probe")):
            self.assertIsNone(hardware.preview_encoder("off"))


def tested_row(encoder, ok=True):
    return {"encoder": encoder, "codec": hardware.codec_of(encoder), "ok": ok,
            "detail": "encoded 6 test frames" if ok else "No capable devices found", "elapsed_ms": 5}


class FirstPreviewRecordTests(unittest.TestCase):
    """Task HW (15 Nov 2026): the window's first preview also tests H.265 and saves this PC's record; the status
    bar's GPU label and its tip name the NVIDIA card plainly and say when exports use it."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_first_preview_saves_the_record_and_the_gpu_tip_names_nvenc(self):
        from main_window import MainWindow
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        result = hardware.summarize([tested_row("h264_nvenc"), tested_row("hevc_nvenc"),
                                     tested_row("av1_nvenc", False)])
        with tempfile.TemporaryDirectory(prefix="cutroom-gpu-record-") as folder:
            window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                with patch.object(hardware, "probe", return_value=result) as probe:
                    self.assertEqual(window._preview_encoder(None), "h264_nvenc")
                    self.assertTrue(hardware.wait_for_later_test(30))
                self.assertEqual([call.kwargs.get("codecs") for call in probe.call_args_list],
                                 [("h264",), ("h264", "hevc")], "H.264 for the preview, then H.265 too")
                saved = hardware.load_record(window.data_dir / hardware.RECORD_NAME)
                self.assertEqual(hardware.confirmed_encoder(saved, "hevc"), "hevc_nvenc", "Saved for Export Media")
                hardware._rows.update({row["encoder"]: row for row in result["tested"]})
                window.preferences.gpu_mode = "auto"
                window._update_gpu_label()
                self.assertEqual(window.gpu_label.text(), "GPU: NVIDIA graphics card (NVENC)")
                self.assertTrue(window.gpu_label.toolTip().endswith("preview playback and export."),
                                window.gpu_label.toolTip())
                window.preferences.gpu_mode = "off"
                window._update_gpu_label()
                self.assertTrue(window.gpu_label.toolTip().endswith("preview playback."),
                                "GPU off: exports start in software")
            finally:
                window.live_preview.stop()
                window.close()
                window.deleteLater()
                self.app.processEvents()


    def test_a_preview_too_small_for_nvenc_uses_software(self):
        from main_window import MainWindow
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        with tempfile.TemporaryDirectory(prefix="cutroom-gpu-small-") as folder:
            window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                tiny, upright = Project.new(), Project.new()
                tiny.width, tiny.height = 64, 36
                upright.width, upright.height = 1080, 1920
                for encoder, project, height, expected in (
                        ("h264_nvenc", tiny, None, None), ("h264_nvenc", upright, 180, None),  # 102 x 180.
                        ("h264_nvenc", upright, 360, "h264_nvenc"), ("h264_qsv", tiny, None, "h264_qsv")):
                    with self.subTest(encoder=encoder, size=(project.width, project.height, height)), \
                            patch.object(hardware, "probe", return_value={"encoder": encoder, "tested": []}):
                        self.assertEqual(window._preview_encoder(None, project, height), expected)
                hardware.wait_for_later_test(30)
            finally:
                window.live_preview.stop()
                window.close()
                window.deleteLater()
                self.app.processEvents()


@unittest.skipUnless(ffmpeg_ok(), "FFmpeg is needed")
class GpuPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-gpu-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "source.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2",
                        "-f", "lavfi", "-i", "sine=frequency=500:duration=2", "-c:v", "libx264", "-threads", "1",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.source)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 30
        project.sources = [engine.probe_media(self.source)]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 2000)]
        return project

    def test_software_key_unchanged_and_export_defaults_to_software(self):
        from main_window import MainWindow
        cache = self.root / "cache-sw"
        result = prepare_range(self.project(), FrameRange(0, 60), cache, height=180)
        again = prepare_range(self.project(), FrameRange(0, 60), cache, height=180, video_encoder=None)
        self.assertTrue(again.cache_hit)
        self.assertEqual(result.path, again.path)
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            with patch("hardware.probe", return_value={"encoder": "h264_qsv", "label": "x", "detail": "x", "tested": []}):
                self.assertIsNone(window._export_encoder(None), "Export must stay software unless enabled")
                self.assertEqual(window._preview_encoder(None), "h264_qsv")
                window.preferences.gpu_mode = "off"
                self.assertIsNone(window._preview_encoder(None))
        finally:
            window.live_preview.stop()
            window.close()
            window.deleteLater()

    def test_verified_hardware_preview_matches_software_timing_and_quality(self):
        hardware.reset_for_tests()
        probe = hardware.probe()
        if not probe["encoder"]:
            self.skipTest("No hardware H.264 encoder passed the operation test on this machine: " + probe["detail"])
        cache = self.root / "cache-hw"
        project = self.project()
        software = prepare_range(project, FrameRange(0, 60), cache, height=180)
        hardware_result = prepare_range(project, FrameRange(0, 60), cache, height=180, video_encoder=probe["encoder"])
        self.assertNotEqual(software.path, hardware_result.path, "Hardware and software previews are keyed separately")

        def frames(path):
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "frame=pts_time", "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                                 timeout=60, **engine._process_options()).stdout.split()
            return [value.strip(",") for value in out]  # ffprobe may append side-data separators.
        self.assertEqual(frames(software.path), frames(hardware_result.path), "Same frame count and timestamps")
        psnr = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(hardware_result.path), "-i", str(software.path),
                               "-lavfi", "[0:v][1:v]psnr", "-f", "null", "-"], capture_output=True, text=True,
                              timeout=60, **engine._process_options()).stderr
        average = float(re.search(r"average:([0-9.]+|inf)", psnr).group(1).replace("inf", "99"))
        self.assertGreater(average, 35.0, psnr[-500:])


if __name__ == "__main__":
    unittest.main()
