"""Hardware HEVC / AV1 encoder tests, Fast export (hardware) and the YouTube Upload master preset.

Phase E wave 1 (deep research 13 Nov 2026; combined report ranks 7 and 20; report 05 sections 2.1 and 2.2). A hardware
path is used only when this PC's operation test confirmed it; the real-encode test skips with the reason otherwise.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import export_defaults
import hardware
import media_engine as engine
from project import Project


def ffmpeg_tools():
    try:
        return engine.discover_tools()
    except Exception:  # noqa: BLE001 - no FFmpeg on this PC: the real-encode tests skip.
        return None


def add_footage(project, width, height):
    """A video of ``width`` x ``height`` on the project's first track (what the 1440p rule looks at)."""
    from project import Clip, Source
    project.sources.append(Source("footage", "C:/fixtures/footage.mp4", "footage", "Video", 10_000, True, True,
                                  width=width, height=height, fps=30.0))
    video = next(track for track in project.tracks if track.kind == "Video")
    project.clips.append(Clip("footage-clip", "footage", video.id, 0, 0, 1000))


def row(encoder, ok, detail=""):
    return {"encoder": encoder, "codec": hardware.codec_of(encoder), "ok": ok,
            "detail": detail or ("encoded 6 test frames" if ok else "Cannot load nvcuda.dll"), "elapsed_ms": 5}


RECORD_OK = hardware.summarize([row("h264_nvenc", False), row("h264_qsv", True), row("hevc_qsv", True),
                                row("av1_qsv", False, "This version of runtime doesn't support AV1 encoding")])
RECORD_FAILING = hardware.summarize([row("h264_qsv", False, "Error initializing the MFX video core"),
                                     row("hevc_qsv", False, "Error initializing the MFX video core")])


class EncoderTableTests(unittest.TestCase):
    def test_hevc_and_av1_rows_are_tested_like_h264(self):
        for vendor in ("nvenc", "qsv", "amf"):
            for codec in ("h264", "hevc", "av1"):
                name = f"{codec}_{vendor}"
                self.assertIn(name, hardware.ENCODER_ARGS)
                self.assertEqual(hardware.ENCODER_ARGS[name][:2], ["-c:v", name])
                self.assertEqual(hardware.codec_of(name), codec)
        for name in ("hevc_nvenc", "hevc_qsv", "hevc_amf"):
            self.assertEqual(hardware.ENCODER_ARGS[name][-2:], ["-tag:v", "hvc1"], "Windows / Apple players open it")
        self.assertEqual(hardware.LABELS["h264_qsv"], "Intel Quick Sync", "The status bar's label is unchanged")
        self.assertEqual(hardware.LABELS["hevc_qsv"], "Intel Quick Sync H.265 (HEVC)")

    def test_probe_tests_only_listed_encoders_and_keeps_h264_for_previews(self):
        listed = " V..... h264_qsv  x\n V..... hevc_qsv  x\n V..... av1_qsv  x\n"
        results = {"h264_qsv": True, "hevc_qsv": True, "av1_qsv": False}
        tested = []

        def fake_test(_ffmpeg, encoder, _cancel):
            tested.append(encoder)
            return row(encoder, results[encoder])

        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        with patch("hardware.engine.discover_tools", return_value=("ffmpeg", "ffprobe")), \
                patch("hardware.subprocess.run", return_value=subprocess.CompletedProcess([], 0, listed, "")), \
                patch("hardware._test", side_effect=fake_test):
            self.assertEqual(hardware.preview_encoder("auto"), "h264_qsv")
            self.assertEqual(tested, ["h264_qsv"], "A preview tests only the H.264 encoders")
            result = hardware.probe()
            self.assertEqual(tested, ["h264_qsv", "hevc_qsv", "av1_qsv"], "Each encoder is tested once per process")
            with tempfile.TemporaryDirectory() as folder:
                saved = Path(folder) / hardware.RECORD_NAME
                hardware.probe(record_path=saved)
                self.assertTrue(saved.is_file())
        self.assertEqual(result["working"], {"h264": "h264_qsv", "hevc": "hevc_qsv", "av1": None})
        self.assertEqual(result["encoder"], "h264_qsv")
        self.assertIn("Intel Quick Sync H.265 (HEVC)", result["detail"])
        self.assertEqual(hardware.cached_probe()["working"]["hevc"], "hevc_qsv")

    def test_only_a_passed_test_row_confirms_an_encoder(self):
        self.assertEqual(hardware.confirmed_encoder(RECORD_OK, "hevc"), "hevc_qsv")
        self.assertIsNone(hardware.confirmed_encoder(RECORD_OK, "av1"))
        forged = {"working": {"hevc": "hevc_qsv"}, "tested": []}
        self.assertIsNone(hardware.confirmed_encoder(forged, "hevc"), "A 'working' entry alone is not trusted")
        odd = {"tested": [{"encoder": "hevc_qsv", "codec": "h264", "ok": True}]}
        self.assertIsNone(hardware.confirmed_encoder(odd, "h264"), "The encoder must really be of that codec")
        self.assertIsNone(hardware.confirmed_encoder({"tested": [{"encoder": "libx264", "codec": "h264", "ok": True}]},
                                                     "h264"))
        self.assertIsNone(hardware.confirmed_encoder(None, "h264"))

    def test_the_saved_record_is_trusted_only_on_this_pc_and_while_fresh(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "data" / hardware.RECORD_NAME
            self.assertIsNone(hardware.load_record(path), "Missing")
            hardware.save_record(path, RECORD_OK)
            loaded = hardware.load_record(path)
            self.assertEqual(hardware.confirmed_encoder(loaded, "h264"), "h264_qsv")
            later = datetime.now(timezone.utc) + timedelta(days=hardware.RECORD_MAX_AGE_DAYS + 1)
            self.assertIsNone(hardware.load_record(path, now=later), "Old records are tested again")
            other = dict(RECORD_OK, pc=dict(RECORD_OK["pc"], computer="ANOTHER-PC"))
            hardware.save_record(path, other)
            self.assertIsNone(hardware.load_record(path), "Another computer's record")
            path.write_text("{ damaged", encoding="utf-8")
            self.assertIsNone(hardware.load_record(path))
            path.write_text(json.dumps(dict(RECORD_OK, version=99)), encoding="utf-8")
            self.assertIsNone(hardware.load_record(path))


# FFmpeg 9.0.2's h264_nvenc test on the owner's RTX 2060 with driver 526.47 (14 Nov 2026), word for word.
NVENC_TOO_OLD = (
    "[h264_nvenc @ 000001a4442c38c0] Driver does not support the required nvenc API version. "
    "Required: 13.1 Found: 12.0\n"
    "[h264_nvenc @ 000001a4442c38c0] The minimum required Nvidia driver for nvenc is 610.00 or newer\n"
    "[vost#0:0/h264_nvenc @ 000001a4442bfe40] [enc:h264_nvenc @ 000001a4442980c0] Error while opening encoder - maybe "
    "incorrect parameters such as bit_rate, rate, width or height.\n")
UPDATE_NVIDIA = "Update the NVIDIA driver to version 610 or newer to export with the graphics card"


class DriverTooOldTests(unittest.TestCase):
    def failed_test(self, stderr, encoder="h264_nvenc"):
        failed = subprocess.CompletedProcess([], 1, "", stderr)
        with patch.object(hardware.proc_guard, "run", return_value=failed):
            return hardware._test("ffmpeg", encoder, None)

    def test_an_old_nvidia_driver_is_said_plainly_in_the_record_and_where_it_is_shown(self):
        nvenc = self.failed_test(NVENC_TOO_OLD)
        self.assertFalse(nvenc["ok"])
        self.assertEqual(nvenc["detail"], UPDATE_NVIDIA, "Export Media's note shows the row's detail")
        self.assertEqual(nvenc["driver_update"], UPDATE_NVIDIA)
        self.assertIn("nvenc API version", nvenc["error"], "FFmpeg's own line is kept")
        alone = hardware.summarize([nvenc, row("hevc_nvenc", False)])
        self.assertEqual(alone["driver_update"], UPDATE_NVIDIA)
        self.assertEqual(alone["detail"], "No hardware encoder passed an operation test; software encoding is used. "
                         + UPDATE_NVIDIA, "Preferences and the status bar's GPU tip show the probe's detail")
        with_qsv = hardware.summarize([nvenc, row("h264_qsv", True)])
        self.assertEqual(with_qsv["encoder"], "h264_qsv")
        self.assertEqual(with_qsv["detail"], "Verified on this PC: Intel Quick Sync. " + UPDATE_NVIDIA)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / hardware.RECORD_NAME
            hardware.save_record(path, alone)
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["driver_update"], UPDATE_NVIDIA, "Kept in the saved file")
            # Changed 15 Nov 2026 (task HW): a record that told the owner to update a driver is never trusted again
            # (the advice is out of date once he does it); the first preview tests again and saves a new one.
            self.assertIsNone(hardware.load_record(path), "Tested again, never trusted")
        note = export_defaults.fast_export_choice(alone, "h264")["note"]
        self.assertIn(UPDATE_NVIDIA, note)
        self.assertIn("software encoder", note)

    def test_other_vendor_wordings(self):
        self.assertEqual(hardware.driver_advice(NVENC_TOO_OLD.splitlines()[0]),
                         "Update the NVIDIA driver to export with the graphics card", "No version named: none said")
        self.assertEqual(hardware.driver_advice("[hevc_cuvid] Used Nvidia driver is too old to perform a capability "
                                                "check.\nThe minimum required version is 378.66. Continuing blind."),
                         "Update the NVIDIA driver to export with the graphics card")
        self.assertEqual(hardware.driver_advice("[hevc_amf @ 0] 10-bit encoder is not supported by AMD GPU drivers "
                                                "versions lower than 23.30."),
                         "Update the AMD driver to version 23.30 or newer to export with the graphics card")
        for other in ("Cannot load nvcuda.dll", "[h264_qsv @ 0] Error creating a MFX session: -9.", "", None):
            self.assertEqual(hardware.driver_advice(other), "")

    def test_other_failures_keep_ffmpegs_line_and_the_old_detail(self):
        missing = self.failed_test("[h264_nvenc @ 0] Cannot load nvcuda.dll\nError while opening encoder\n")
        self.assertEqual(missing["detail"], "[h264_nvenc @ 0] Cannot load nvcuda.dll")
        self.assertNotIn("driver_update", missing)
        record = hardware.summarize([missing])
        self.assertEqual(record["driver_update"], "")
        self.assertEqual(record["detail"], "No hardware encoder passed an operation test; software encoding is used.")
        self.assertEqual(RECORD_OK["detail"], "Verified on this PC: Intel Quick Sync, Intel Quick Sync H.265 (HEVC)")


class _Key:
    """A registry key of _Registry (a context manager like winreg's keys)."""

    def __init__(self, path):
        self.path = path

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _Registry:
    """A stand-in for winreg: ``tree`` maps a subkey name of the display class to its values (None: access
    denied, as Windows answers for "Properties")."""
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, tree, *, missing=False):
        self.tree, self.missing, self.opened = tree, missing, []

    def OpenKey(self, parent, name):  # noqa: N802 - winreg's names.
        self.opened.append(name)
        if parent == "HKLM":
            if self.missing or name != hardware.DISPLAY_CLASS_KEY:
                raise OSError("not found")
            return _Key(None)
        if self.tree.get(name) is None:
            raise PermissionError("[WinError 5] Access is denied")
        return _Key(name)

    def EnumKey(self, key, index):  # noqa: N802
        names = list(self.tree)
        if index >= len(names):
            raise OSError("no more")
        return names[index]

    def QueryValueEx(self, key, value):  # noqa: N802
        values = self.tree[key.path]
        if value not in values:
            raise FileNotFoundError(value)
        return values[value], 1


def display_class(nvidia="32.0.15.2647"):
    """The owner's laptop: an empty old adapter, the Intel UHD 630 and the RTX 2060 (32.0.15.2647 is driver 526.47,
    32.0.16.2124 is 621.24), and two subkeys that are not adapters."""
    return {"0000": {}, "0001": {"DriverDesc": "Intel(R) UHD Graphics 630", "DriverVersion": "27.20.100.8783"},
            "0002": {"DriverDesc": "NVIDIA GeForce RTX 2060", "DriverVersion": nvidia},
            "Configuration": {}, "Properties": None}


class DriverRecordTests(unittest.TestCase):
    """Task HW (15 Nov 2026): the owner updated the RTX 2060's driver (526.47 -> 621.24) and NVENC began to work; the
    saved record must see such an update by itself."""

    def test_the_display_adapters_drivers_are_read_from_the_registry(self):
        registry = _Registry(dict(display_class(), **{"0004": None}))
        self.assertEqual(hardware.graphics_drivers(registry),
                         ["Intel(R) UHD Graphics 630: 27.20.100.8783", "NVIDIA GeForce RTX 2060: 32.0.15.2647"])
        self.assertIn("0004", registry.opened, "A closed adapter key is skipped, not an error")
        self.assertNotIn("Properties", registry.opened, "Only adapter keys (0000, 0001, ...) are opened")
        self.assertEqual(hardware.graphics_drivers(_Registry({}, missing=True)), [], "No display class: nothing")
        no_name = {"0003": {"DriverVersion": "1.2.3"}}
        self.assertEqual(hardware.graphics_drivers(_Registry(no_name)), ["0003: 1.2.3"])

    def test_the_fingerprint_has_the_drivers_on_windows_only(self):
        with patch.object(hardware.sys, "platform", "win32"), \
                patch.object(hardware, "graphics_drivers", return_value=["NVIDIA GeForce RTX 2060: 32.0.16.2124"]):
            self.assertEqual(hardware.fingerprint("")["graphics_drivers"], ["NVIDIA GeForce RTX 2060: 32.0.16.2124"])
        with patch.object(hardware.sys, "platform", "linux"), \
                patch.object(hardware, "graphics_drivers", side_effect=AssertionError("not read elsewhere")):
            self.assertEqual(set(hardware.fingerprint("")), {"computer", "ffmpeg", "ffmpeg_size", "ffmpeg_mtime"},
                             "Other systems: as before")

    def test_a_driver_update_makes_the_saved_record_untrusted(self):
        real = hardware.graphics_drivers
        with patch.object(hardware.sys, "platform", "win32"), tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / hardware.RECORD_NAME
            with patch.object(hardware, "graphics_drivers", lambda: real(_Registry(display_class("32.0.15.2647")))):
                hardware.save_record(path, hardware.summarize([row("h264_qsv", True), row("h264_nvenc", False)]))
                self.assertEqual(hardware.confirmed_encoder(hardware.load_record(path), "h264"), "h264_qsv",
                                 "The same driver: trusted")
            with patch.object(hardware, "graphics_drivers", lambda: real(_Registry(display_class("32.0.16.2124")))):
                self.assertIsNone(hardware.load_record(path), "Driver 526.47 -> 621.24: tested again")

    def test_the_first_preview_tests_h265_after_its_answer_and_saves_the_record(self):
        listed = " V..... h264_nvenc  x\n V..... hevc_nvenc  x\n V..... av1_nvenc  x\n"
        tested = []

        def fake_test(_ffmpeg, encoder, _cancel):
            tested.append(encoder)
            return row(encoder, encoder != "av1_nvenc")

        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        with tempfile.TemporaryDirectory() as folder, \
                patch("hardware.engine.discover_tools", return_value=("ffmpeg", "ffprobe")), \
                patch("hardware.subprocess.run", return_value=subprocess.CompletedProcess([], 0, listed, "")), \
                patch("hardware._test", side_effect=fake_test):
            path = Path(folder) / "data" / hardware.RECORD_NAME
            path.parent.mkdir()
            self.assertEqual(hardware.preview_encoder("auto", record_path=path), "h264_nvenc")
            self.assertTrue(hardware.wait_for_later_test(30))
            self.assertEqual(tested, ["h264_nvenc", "hevc_nvenc"], "H.265 too; AV1 only in Preferences' test")
            saved = hardware.load_record(path)
            self.assertIsNotNone(saved, "The first preview's test is this PC's record")
            self.assertEqual((hardware.confirmed_encoder(saved, "h264"), hardware.confirmed_encoder(saved, "hevc")),
                             ("h264_nvenc", "hevc_nvenc"))
            path.unlink()
            self.assertEqual(hardware.preview_encoder("auto", record_path=path), "h264_nvenc")
            self.assertTrue(hardware.wait_for_later_test(30))
            self.assertFalse(path.exists(), "Once per session: later previews do not test or write again")
            self.assertEqual(tested, ["h264_nvenc", "hevc_nvenc"])

    def test_the_preview_does_not_wait_for_the_h265_test(self):
        listed = " V..... h264_qsv  x\n V..... hevc_qsv  x\n"
        release = __import__("threading").Event()

        def fake_test(_ffmpeg, encoder, _cancel):
            if encoder.startswith("hevc_"):
                release.wait(10)  # A slow H.265 test: the preview's answer must not wait for it.
            return row(encoder, True)

        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        with tempfile.TemporaryDirectory() as folder, \
                patch("hardware.engine.discover_tools", return_value=("ffmpeg", "ffprobe")), \
                patch("hardware.subprocess.run", return_value=subprocess.CompletedProcess([], 0, listed, "")), \
                patch("hardware._test", side_effect=fake_test):
            path = Path(folder) / hardware.RECORD_NAME
            started = time.monotonic()
            self.assertEqual(hardware.preview_encoder("auto", record_path=path), "h264_qsv")
            self.assertLess(time.monotonic() - started, 5, "Answered before the H.265 test ended")
            self.assertFalse(path.exists())
            release.set()
            self.assertTrue(hardware.wait_for_later_test(30))
            self.assertEqual(hardware.confirmed_encoder(hardware.load_record(path), "hevc"), "hevc_qsv")
            gone = Path(folder) / "closed" / hardware.RECORD_NAME
        hardware.reset_for_tests()
        with patch("hardware.engine.discover_tools", return_value=("ffmpeg", "ffprobe")), \
                patch("hardware.subprocess.run", return_value=subprocess.CompletedProcess([], 0, listed, "")), \
                patch("hardware._test", side_effect=lambda _f, encoder, _c: row(encoder, True)):
            hardware.preview_encoder("auto", record_path=gone)
            self.assertTrue(hardware.wait_for_later_test(30))
        self.assertFalse(gone.parent.exists(), "A data folder that is gone is not made again")

    def test_nvenc_is_not_chosen_below_its_smallest_picture(self):
        """Measured 15 Nov 2026 (RTX 2060, driver 621.24): h264_nvenc refuses pictures under 145 x 49 ("Frame Dimension
        less than the minimum supported value"), hevc_nvenc under 129 x 33."""
        for encoder, good, small in (("h264_nvenc", (146, 50), ((64, 36), (144, 400), (400, 48), (1080, 48))),
                                     ("hevc_nvenc", (130, 34), ((128, 400), (400, 32)))):
            self.assertTrue(hardware.fits(encoder, *good), encoder)
            self.assertTrue(hardware.fits(encoder, 1080, 1920), encoder)
            for size in small:
                self.assertFalse(hardware.fits(encoder, *size), (encoder, size))
        self.assertTrue(hardware.fits("h264_qsv", 64, 36), "No limit kept for Quick Sync (it took 32 x 32 here)")
        self.assertTrue(hardware.fits("h264_nvenc", None, None), "An unknown size is allowed")

    @unittest.skipUnless(ffmpeg_tools(), "FFmpeg is needed")
    def test_the_smallest_sizes_are_nvencs_own_on_this_pc(self):
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        record = hardware.probe(codecs=("h264", "hevc"))
        ffmpeg, _ = ffmpeg_tools()
        checked = 0
        for encoder, (width, height) in hardware.MIN_SIZE.items():
            if hardware.confirmed_encoder({"tested": [r for r in record["tested"] if r["encoder"] == encoder]},
                                          hardware.codec_of(encoder)) is None:
                continue
            for size, works in (((width + 1, height + 1), True), ((width - 1, height + 1), False),
                                ((width + 1, height - 1), False)):
                command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i",
                           f"testsrc2=s={size[0]}x{size[1]}:r=30:d=0.2", "-frames:v", "6", "-an",
                           *hardware.ENCODER_ARGS[encoder], "-f", "null", "-"]
                done = subprocess.run(command, capture_output=True, text=True, timeout=60, **engine._process_options())
                self.assertEqual(done.returncode == 0, works, (encoder, size, done.stderr[-300:]))
                checked += 1
        if not checked:
            self.skipTest("NVENC did not pass this PC's test: " + record["detail"])

    def test_the_nvidia_card_is_named_plainly(self):
        self.assertEqual(hardware.LABELS["h264_nvenc"], "NVIDIA graphics card (NVENC)")
        self.assertEqual(hardware.LABELS["hevc_nvenc"], "NVIDIA graphics card (NVENC) H.265 (HEVC)")
        record = hardware.summarize([row("h264_nvenc", True), row("hevc_nvenc", True)])
        self.assertEqual(record["label"], "NVIDIA graphics card (NVENC)", "The status bar's GPU: label")
        self.assertIn("Verified on this PC: NVIDIA graphics card (NVENC)", record["detail"])


RECORD_NVENC = hardware.summarize([row("h264_nvenc", True), row("h264_qsv", True), row("hevc_nvenc", True),
                                   row("hevc_qsv", True), row("av1_nvenc", False, "No capable devices found")])


class FastExportChoiceTests(unittest.TestCase):
    def test_nvenc_is_the_starting_encoder_where_the_test_confirmed_it(self):
        self.assertTrue(export_defaults.default_fast_export(RECORD_NVENC, "h264"))
        self.assertEqual(export_defaults.starting_encoder(RECORD_NVENC), {"fast_export": True})
        choice = export_defaults.fast_export_choice(RECORD_NVENC, "h264")
        self.assertEqual((choice["available"], choice["encoder"], choice["default"]), (True, "h264_nvenc", True))
        for words in ("NVIDIA graphics card (NVENC) passed the test", "VMAF 99.7", "on at the start", "untick"):
            self.assertIn(words, choice["note"])
        qsv_first = dict(RECORD_NVENC, tested=list(reversed(RECORD_NVENC["tested"])))
        self.assertEqual(export_defaults.fast_export_choice(qsv_first, "h264")["encoder"], "h264_nvenc",
                         "The measured encoder, whatever the order of the rows")
        hevc = export_defaults.fast_export_choice(RECORD_NVENC, "hevc")
        self.assertEqual((hevc["encoder"], hevc["default"]), ("hevc_nvenc", False), "H.265 by hand only")
        for record in (RECORD_OK, RECORD_FAILING, None, {"tested": [row("h264_nvenc", False)]}):
            with self.subTest(record=bool(record)):
                self.assertFalse(export_defaults.default_fast_export(record, "h264"), "Quick Sync stays off")
                self.assertIsNone(export_defaults.starting_encoder(record))
                self.assertFalse(export_defaults.fast_export_choice(record, "h264")["default"])
        self.assertFalse(export_defaults.default_fast_export(RECORD_NVENC, "hevc"))
        self.assertFalse(export_defaults.default_fast_export(RECORD_NVENC, "prores422hq"))

    def test_direct_final_export_uses_nvenc_only_where_confirmed(self):
        project = Project.new("Talk")
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / "Talk.cutroom.json"
            direct = export_defaults.direct_settings(project, saved, hardware_record=RECORD_NVENC)
            self.assertEqual((direct["fast_export"], direct["video_encoder"]), (True, "h264_nvenc"))
            for record in (None, RECORD_OK):
                plain = export_defaults.direct_settings(project, saved, hardware_record=record)
                self.assertEqual((plain["fast_export"], plain["video_encoder"]), (False, None))
            self.assertIsNone(export_defaults.direct_settings(project, saved)["video_encoder"])

    def test_hardware_ok(self):
        h264 = export_defaults.fast_export_choice(RECORD_OK, "h264")
        self.assertEqual((h264["available"], h264["encoder"]), (True, "h264_qsv"))
        self.assertIn("VMAF", h264["note"])
        hevc = export_defaults.fast_export_choice(RECORD_OK, "hevc")
        self.assertEqual((hevc["available"], hevc["encoder"]), (True, "hevc_qsv"))

    def test_hardware_failing_falls_back_to_software_with_a_note(self):
        choice = export_defaults.fast_export_choice(RECORD_FAILING, "hevc")
        self.assertEqual((choice["available"], choice["encoder"]), (False, None))
        self.assertIn("software encoder", choice["note"])
        self.assertIn("MFX", choice["note"], "The test's own reason is shown")

    def test_no_test_yet_and_other_formats(self):
        choice = export_defaults.fast_export_choice(None, "h264")
        self.assertEqual((choice["available"], choice["encoder"]), (False, None))
        self.assertIn("Not tested on this PC yet", choice["note"])
        for codec in ("av1", "prores4444", "mp3"):
            self.assertFalse(export_defaults.fast_export_choice(RECORD_OK, codec)["available"])


class UploadMasterTests(unittest.TestCase):
    def test_the_table_is_one_dated_constant_with_its_source(self):
        table = export_defaults.YOUTUBE_UPLOAD
        self.assertEqual(table["source"], "https://support.google.com/youtube/answer/1722171")
        self.assertEqual(table["read"], "2026-11-13")
        checked = {short: (std, high) for short, std, high, ok in table["sdr_bitrates_mbps"] if ok}
        self.assertEqual(checked[1080], (8.0, 12.0), "Report 05: 1080p30 8 Mbps, 1080p60 12 Mbps")
        self.assertEqual(checked[2160][0], 45.0, "Report 05: 4K30 35-45 Mbps (the upper value for a master)")

    def test_arguments_for_1080p30(self):
        args = export_defaults.upload_master_args(1920, 1080, 30)
        video = args["video_args"]
        pairs = dict(zip(video[::2], video[1::2]))
        self.assertEqual(pairs["-c:v"], "libx264")
        self.assertEqual(pairs["-profile:v"], "high")
        self.assertEqual(pairs["-b:v"], "8000k")
        self.assertEqual(pairs["-bf"], "2")
        self.assertEqual(pairs["-g"], "15", "Closed GOP at half the frame rate")
        self.assertEqual(pairs["-flags"], "+cgop")
        self.assertEqual(pairs["-coder"], "cabac")
        self.assertEqual(pairs["-pix_fmt"], "yuv420p")
        self.assertEqual(args["audio_args"], ["-c:a", "aac", "-profile:a", "aac_low", "-b:a", "384k"])
        self.assertEqual((args["true_peak_db"], args["loudness_target"]), (-1.5, -14.0))

    def test_bitrate_and_gop_follow_size_and_frame_rate(self):
        self.assertEqual(export_defaults.upload_master_args(1920, 1080, 60)["bitrate_mbps"], 12.0)
        self.assertEqual(export_defaults.upload_master_args(1920, 1080, 60)["gop"], 30)
        self.assertEqual(export_defaults.upload_master_args(1920, 1080, "30000/1001")["gop"], 15)
        self.assertEqual(export_defaults.upload_master_args(1920, 1080, 25)["gop"], 12)
        self.assertEqual(export_defaults.upload_bitrate_mbps(1080, 1920, 30), 8.0, "Shorts: the short side counts")
        self.assertEqual(export_defaults.upload_bitrate_mbps(2560, 1440, 30), 16.0)
        self.assertEqual(export_defaults.upload_bitrate_mbps(3840, 2160, 30), 45.0)
        self.assertEqual(export_defaults.upload_bitrate_mbps(1280, 720, "60000/1001"), 7.5)
        self.assertEqual(export_defaults.upload_bitrate_mbps(7680, 4320, 30), 45.0, "Bigger: the largest row")

    def test_size_by_shape_with_1080p_as_the_default(self):
        landscape, vertical = Project.new("L"), Project.new("V")
        vertical.width, vertical.height = 1080, 1920
        self.assertEqual(export_defaults.upload_master_size(landscape), (1920, 1080))
        # The owner's decision 52 (R18, 14 Nov 2026): 1440p only from footage of 1440p or more.
        self.assertEqual(export_defaults.upload_master_size(landscape, prefer_1440=True), (1920, 1080))
        add_footage(landscape, 2560, 1440)
        self.assertEqual(export_defaults.upload_master_size(landscape, prefer_1440=True), (2560, 1440))
        self.assertEqual(export_defaults.upload_master_size(vertical), (1080, 1920))

    @unittest.skipUnless(ffmpeg_tools(), "FFmpeg is needed")
    def test_ffmpeg_accepts_the_arguments_and_writes_high_profile_with_b_frames(self):
        ffmpeg, ffprobe = ffmpeg_tools()
        args = export_defaults.upload_master_args(1920, 1080, 30)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "master.mp4"
            command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi", "-i",
                       "testsrc2=s=1920x1080:r=30:d=1", "-f", "lavfi", "-i", "sine=f=440:d=1:sample_rate=48000",
                       *args["video_args"], *args["audio_args"], "-ar", "48000", "-ac", "2",
                       "-movflags", "+faststart", str(out)]
            done = subprocess.run(command, capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 0, done.stderr)
            info = json.loads(subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "stream=codec_name,profile,has_b_frames,bit_rate,sample_rate",
                 "-of", "json", str(out)], capture_output=True, text=True, timeout=30).stdout)
        video, audio = info["streams"][0], info["streams"][1]
        self.assertEqual((video["codec_name"], video["profile"]), ("h264", "High"))
        self.assertGreaterEqual(int(video["has_b_frames"]), 1)
        self.assertEqual((audio["codec_name"], audio["profile"], audio["sample_rate"]), ("aac", "LC", "48000"))


class _Checks:
    """A stand-in content policy: every file is "ok" unless named in ``blocked``; the checked files are kept."""

    def __init__(self, blocked=()):
        self.blocked, self.checked = set(blocked), []

    def warm(self):
        pass

    def check_file(self, path, **_facts):
        from types import SimpleNamespace
        self.checked.append(str(path))
        return SimpleNamespace(status="blocked" if Path(path).name in self.blocked else "ok")


def _small_plan(file_mb):
    """export_defaults.whatsapp_plan with a tiny file budget, so a few seconds split into parts."""
    from functools import partial
    return patch.object(export_defaults, "whatsapp_plan", partial(export_defaults.whatsapp_plan, file_mb=file_mb))


class WhatsAppExportTests(unittest.TestCase):
    """The owner's decision 52 (R17): Export Media's WhatsApp setting writes every file of
    export_defaults.whatsapp_renders through main_window.export_work, each under its size, and names them all."""

    def project(self, root=None, seconds=6):
        from project import Editor
        editor = Editor(Project.new("Talk"))
        editor.project.width, editor.project.height, editor.project.fps = 640, 360, 30
        if root is None:  # No real media: the render is a stand-in.
            from project import Source
            source = editor.add_source(Source("talk", "C:/fixtures/talk.mp4", "talk", "Video", seconds * 1000,
                                              True, True, width=640, height=360, fps=30.0))
        else:
            ffmpeg, _ffprobe = ffmpeg_tools()
            path = Path(root) / "source.mp4"
            subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                            f"testsrc2=s=640x360:r=30:d={seconds}", "-f", "lavfi", "-i",
                            f"anoisesrc=d={seconds}:c=pink:a=0.2:r=48000", "-map", "0:v", "-map", "1:a",
                            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
                            "-shortest", str(path)], check=True, capture_output=True, timeout=120)
            source = editor.add_source(engine.probe_media(path))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
        return editor.project

    SETTINGS = {"codec": "h264", "upload_master": "whatsapp", "width": 640, "height": 360, "range": "all"}

    @unittest.skipUnless(ffmpeg_tools(), "FFmpeg is needed")
    def test_a_whatsapp_export_writes_parts_under_the_size_limit(self):
        import threading
        import main_window
        with tempfile.TemporaryDirectory(prefix="cutroom-whatsapp-export-") as folder:
            policy = _Checks()
            destination = Path(folder) / "talk.mp4"
            with _small_plan(0.3):  # 6 s in files of 0.3 MB: two parts of 3 s.
                work, sound_only = main_window.export_work(self.project(folder), destination, dict(self.SETTINGS),
                                                           overwrite=False, content_policy=policy)
                said = []
                first = work(threading.Event(), lambda value: said.append(value) if isinstance(value, str) else None)
            self.assertFalse(sound_only)
            parts = work.notes["parts"]
            self.assertEqual([Path(path).name for path in parts], ["talk - part 1 of 2.mp4", "talk - part 2 of 2.mp4"])
            self.assertEqual(str(first), parts[0])
            self.assertFalse(destination.exists(), "Only the parts are written")
            self.assertEqual(policy.checked, parts, "The content policy checks every part")
            self.assertIn("WhatsApp part 2 of 2...", said)
            for path in parts:
                size = Path(path).stat().st_size
                self.assertLess(size, 0.3 * 1_000_000, path)
                self.assertGreater(size, 0.1 * 1_000_000, "Each part holds its half of the talk")

    def test_a_blocked_or_cancelled_part_leaves_no_files(self):
        import threading
        import main_window
        from media_engine import MediaError, RenderCancelled

        def fake_render(project, out, *, video_encoder=None, **options):
            self.assertIsNone(video_encoder, "WhatsApp is always the software encoder")
            if fail and Path(out).name.startswith("talk - part 2"):
                raise RenderCancelled("Cancelled.")
            Path(out).write_bytes(b"x")
            return out
        with tempfile.TemporaryDirectory(prefix="cutroom-whatsapp-fake-") as folder, _small_plan(0.3), \
                patch("main_window.render_project", fake_render):
            destination = Path(folder) / "talk.mp4"
            for fail, blocked, error in ((True, (), RenderCancelled),
                                         (False, ("talk - part 2 of 2.mp4",), MediaError)):
                with self.subTest(blocked=blocked):
                    work, _sound_only = main_window.export_work(self.project(), destination, dict(self.SETTINGS),
                                                                overwrite=False, content_policy=_Checks(blocked))
                    with self.assertRaises(error):
                        work(threading.Event(), None)
                    self.assertEqual(list(Path(folder).iterdir()), [], "No half set of parts is left")

    def test_export_complete_names_every_part(self):
        import main_window
        from types import SimpleNamespace
        from unittest import mock
        bar = mock.MagicMock()
        window = SimpleNamespace(_queue_item=None, open_folder_button=mock.MagicMock(), statusBar=lambda: bar)
        folder = Path(tempfile.gettempdir())
        parts = [str(folder / f"talk - part {n} of 3.mp4") for n in (1, 2, 3)]
        main_window.MainWindow._export_succeeded(window, folder / "talk.mp4", None, parts=parts)
        self.assertEqual(bar.showMessage.call_args.args[0],
                         f"Export complete: 3 files in {folder}: talk - part 1 of 3.mp4; talk - part 2 of 3.mp4; "
                         "talk - part 3 of 3.mp4")
        main_window.MainWindow._export_succeeded(window, folder / "one.mp4", None, parts=[str(folder / "one.mp4")])
        self.assertEqual(bar.showMessage.call_args.args[0], f"Export complete: {folder / 'one.mp4'}")


class ExportDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.project = Project.new("Talk")
        self.project_path = Path(self.folder.name) / "Talk.cutroom.json"

    def dialog(self, record, **options):
        from export_dialog import ExportDialog
        dialog = ExportDialog(self.project, project_path=self.project_path, hardware_record=record, **options)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_fast_export_uses_only_the_confirmed_encoder_of_the_format(self):
        dialog = self.dialog(RECORD_OK)
        self.assertTrue(dialog.fast_export_box.isEnabled())
        self.assertFalse(dialog.settings()["fast_export"], "Off by default (owner question 4)")
        dialog.fast_export_box.setChecked(True)
        values = dialog.settings()
        self.assertEqual((values["fast_export"], values["video_encoder"]), (True, "h264_qsv"))
        self.assertIn("Intel Quick Sync", dialog.quality_label.text())
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("hevc"))
        self.assertEqual(dialog.settings()["video_encoder"], "hevc_qsv")
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("prores422hq"))
        self.assertEqual((dialog.settings()["fast_export"], dialog.settings()["video_encoder"]), (False, None))
        self.assertFalse(dialog.fast_export_box.isEnabled())
        restored = self.dialog(RECORD_OK, initial=dict(values))
        self.assertEqual(restored.settings(), values, "The choice survives a retry")

    def test_export_media_starts_with_nvenc_where_this_pc_confirmed_it(self):
        dialog = self.dialog(RECORD_NVENC, initial=export_defaults.starting_encoder(RECORD_NVENC))
        values = dialog.settings()
        self.assertEqual((values["fast_export"], values["video_encoder"]), (True, "h264_nvenc"))
        self.assertIn("NVIDIA graphics card (NVENC) constant quality", dialog.quality_label.text())
        self.assertIn("on at the start", dialog.fast_export_hint.text())
        dialog.fast_export_box.setChecked(False)
        self.assertEqual((dialog.settings()["fast_export"], dialog.settings()["video_encoder"]), (False, None))
        self.assertEqual(self.dialog(RECORD_NVENC, initial=dialog.settings()).settings()["video_encoder"], None,
                         "Unticked by the owner: it stays unticked")
        dialog.fast_export_box.setChecked(True)
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("prores422hq"))
        self.assertIsNone(dialog.settings()["video_encoder"], "ProRes stays on software")
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("h264"))
        dialog.upload_master_combo.setCurrentIndex(dialog.upload_master_combo.findData("1080"))
        self.assertIsNone(dialog.settings()["video_encoder"], "The Upload master stays on software")

    def test_failing_or_absent_test_keeps_software_with_a_note(self):
        for record, words in ((RECORD_FAILING, "passed the test on this PC"), (None, "Not tested on this PC yet")):
            with self.subTest(words=words):
                dialog = self.dialog(record, initial={"fast_export": True})
                self.assertFalse(dialog.fast_export_box.isEnabled())
                self.assertEqual((dialog.settings()["fast_export"], dialog.settings()["video_encoder"]), (False, None))
                self.assertIn(words, dialog.fast_export_hint.text())
                self.assertIn("software encoder", dialog.fast_export_hint.text())

    def test_upload_master_fills_size_and_loudness_and_keeps_software(self):
        add_footage(self.project, 2560, 1440)  # 1440p is offered only for footage of 1440p or more (R18).
        dialog = self.dialog(RECORD_OK)
        dialog.fast_export_box.setChecked(True)
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("hevc"))
        dialog.loudness_combo.setCurrentIndex(dialog.loudness_combo.findData("off"))
        dialog.upload_master_combo.setCurrentIndex(dialog.upload_master_combo.findData("1440"))
        values = dialog.settings()
        self.assertEqual((values["codec"], values["width"], values["height"]), ("h264", 2560, 1440))
        self.assertEqual((values["upload_master"], values["loudness_target"], values["true_peak_db"]),
                         ("1440", -14.0, -1.5))
        self.assertEqual((values["fast_export"], values["video_encoder"]), (False, None),
                         "The Upload master follows YouTube's page with the software encoder")
        self.assertFalse(dialog.quality_combo.isEnabled())
        self.assertIn("16 Mbit/s", dialog.upload_master_hint.text())
        self.assertIn("2026-11-13", dialog.upload_master_hint.text())
        restored = self.dialog(RECORD_OK, initial=dict(values))
        self.assertEqual(restored.settings(), values)
        dialog.upload_master_combo.setCurrentIndex(dialog.upload_master_combo.findData("off"))
        self.assertEqual(dialog.settings()["true_peak_db"], engine.LOUDNESS_TRUE_PEAK_DB)
        self.assertEqual(dialog.settings()["video_encoder"], "h264_qsv", "Fast export applies again")


@unittest.skipUnless(ffmpeg_tools(), "FFmpeg is needed")
class RealHardwareEncodeTests(unittest.TestCase):
    """Encodes the same 1080p frames with software and with each hardware encoder THIS PC's test confirmed."""

    FRAMES = 60  # 120 frames measured on 13 Nov 2026: h264_qsv 3.3x faster than x264, hevc_qsv 11.8x than x265.
    SOURCE = "testsrc2=s=1920x1080:r=30,noise=alls=12:allf=t"  # Moving pictures with grain (not a flat test card).

    def encode(self, args, out):
        ffmpeg, _ = ffmpeg_tools()
        command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "lavfi", "-i", self.SOURCE,
                   "-frames:v", str(self.FRAMES), "-an", *args, str(out)]
        started = time.monotonic()
        done = subprocess.run(command, capture_output=True, text=True, timeout=600, **engine._process_options())
        self.assertEqual(done.returncode, 0, done.stderr[-500:])
        return time.monotonic() - started

    def probe_stream(self, path):
        _, ffprobe = ffmpeg_tools()
        out = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries",
                              "stream=codec_name,nb_read_frames", "-of", "json", str(path)],
                             capture_output=True, text=True, timeout=120).stdout
        return json.loads(out)["streams"][0]

    def test_confirmed_hardware_encoders_against_software(self):
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        record = hardware.probe(codecs=("h264", "hevc"))
        confirmed = {codec: hardware.confirmed_encoder(record, codec) for codec in ("h264", "hevc")}
        if not any(confirmed.values()):
            self.skipTest("No hardware H.264 / HEVC encoder passed the operation test on this PC: " + record["detail"])
        software = {"h264": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"],
                    "hevc": ["-c:v", "libx265", "-preset", "fast", "-crf", "22", "-x265-params", "log-level=error",
                             "-pix_fmt", "yuv420p", "-tag:v", "hvc1"]}
        lines = []
        with tempfile.TemporaryDirectory() as folder:
            for codec, encoder in confirmed.items():
                if not encoder:
                    lines.append(f"{codec}: no confirmed hardware encoder")
                    continue
                hw_out, sw_out = Path(folder) / f"hw-{codec}.mp4", Path(folder) / f"sw-{codec}.mp4"
                hw_time = self.encode(hardware.ENCODER_ARGS[encoder], hw_out)
                sw_time = self.encode(software[codec], sw_out)
                stream = self.probe_stream(hw_out)
                self.assertEqual(stream["codec_name"], codec)
                self.assertEqual(int(stream["nb_read_frames"]), self.FRAMES, "Every frame is written")
                lines.append(f"{codec}: {encoder} {hw_time:.1f} s ({hw_out.stat().st_size / 1e6:.1f} MB) against "
                             f"{software[codec][1]} {sw_time:.1f} s ({sw_out.stat().st_size / 1e6:.1f} MB), "
                             f"{sw_time / hw_time:.1f}x")
        print(f"\nMeasured ({self.FRAMES} frames 1080p30): " + "; ".join(lines), file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
