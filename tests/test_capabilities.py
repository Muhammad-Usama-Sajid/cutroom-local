"""Capability reports distinguish build listings from tested operation."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from capabilities import CapabilitiesCancelled, _codec_names, inspect_capabilities, test_encoder


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cutroom_capabilities_")
        self.directory = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_listed_hardware_is_not_enabled_without_operation_test(self):
        def run(command, **_kwargs):
            if "-version" in command:
                output = "ffmpeg test build\n"
            elif "-encoders" in command:
                output = " V....D libx264 software\n V....D h264_nvenc hardware\n V..... h264_qsv hardware\n"
            else:
                output = " VFS..D h264 decoder\n A....D aac decoder\n"
            return subprocess.CompletedProcess(command, 0, output, "")
        with patch("capabilities.shutil.which", side_effect=lambda name: f"C:/{name}.exe"), \
             patch("capabilities._run", side_effect=run), \
             patch("capabilities._memory", return_value={"total_bytes": 8 * 1024**3, "available_bytes": 4 * 1024**3, "load_percent": 50}), \
             patch("capabilities._gpu_adapters", return_value=([{"name": "Integrated GPU"}], "OS report only")), \
             patch("capabilities.test_encoder", return_value={"encoder": "libx264", "operation_tested": True, "available": True, "detail": "OK"}) as operation:
            report = inspect_capabilities(self.directory)
        operation.assert_called_once()
        self.assertEqual(report["default_mode"], "CPU")
        self.assertEqual(report["available_tested_paths"], ["CPU"])
        self.assertEqual(report["recommended_workers"], 1)
        self.assertEqual(report["available_decoders"], ["aac", "h264"])
        self.assertEqual(len(report["hardware_candidates"]), 2)
        self.assertTrue(all(item["operation_tested"] is False and item["available"] is None for item in report["hardware_candidates"]))

    def test_missing_ffmpeg_and_failed_software_are_clear(self):
        with patch("capabilities.shutil.which", return_value=None), \
             patch("capabilities._gpu_adapters", return_value=([], "No adapter query")):
            report = inspect_capabilities(self.directory)
        self.assertEqual(report["default_mode"], "Unavailable")
        self.assertFalse(report["software"]["operation_tested"])
        self.assertIn("not found", report["software"]["detail"])
        self.assertEqual(report["hardware_candidates"], [])
        result = subprocess.CompletedProcess([], 1, "", "Driver not available")
        with patch("capabilities._run", return_value=result):
            failure = test_encoder("ffmpeg", "h264_qsv")
        self.assertTrue(failure["operation_tested"])
        self.assertFalse(failure["available"])
        self.assertIn("Driver", failure["detail"])

    def test_cancellation_and_unregistered_encoder_do_not_run(self):
        event = threading.Event()
        event.set()
        with patch("capabilities._run") as process:
            with self.assertRaises(CapabilitiesCancelled):
                inspect_capabilities(self.directory, event)
            process.assert_not_called()
        with self.assertRaises(ValueError):
            test_encoder("ffmpeg", "shell command")

    def test_real_existing_software_encoder_works_without_files(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("Existing FFmpeg is unavailable")
        before = list(self.directory.iterdir())
        result = test_encoder(ffmpeg, "libx264")
        self.assertTrue(result["operation_tested"])
        self.assertTrue(result["available"], result["detail"])
        self.assertEqual(before, list(self.directory.iterdir()))


if __name__ == "__main__":
    unittest.main()
