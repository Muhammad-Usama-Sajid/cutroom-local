"""Phase E wave 1 integration: Export Media's Fast export (graphics chip) and Upload master reach the render, a failed
hardware encode is exported once more in software, the per-PC encoder record reaches Export Media, and a retired AI
model saved in the settings is replaced at start-up with a status line.

Batches F (5576a67: hardware.py, export_defaults.py, export_dialog.py) and C (fc9eb6a: model_catalog.py) wired in:
media_engine.render_project takes a matching hardware encoder ahead of its software arguments and the Upload master's
video / audio arguments; main_window.export_work passes them; MainWindow gives ExportDialog hardware_record and calls
model_catalog.migrate_settings_file at start-up. The real hardware encode skips, with the reason, on a PC whose own
encoder test confirmed nothing (this laptop has Intel Quick Sync).
"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import export_defaults
import hardware
import media_engine as engine
from media_engine import MediaError, RenderCancelled
import model_catalog
from project import Editor, Project

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
HAS_FFMPEG = bool(shutil.which("ffmpeg"))
SOFTWARE_H264 = ["-c:v", "libx264", "-preset", engine.EXPORT_PRESETS["High"]["preset"],
                 "-crf", str(engine.EXPORT_PRESETS["High"]["crf"]), "-threads", "2", "-pix_fmt", "yuv420p"]


def make_source(path: Path, *, width=320, height=180, seconds=2) -> Path:
    """A small H.264 / AAC file with a moving picture and stereo noise (it fills the AAC bitrate, as speech with
    music does; a pure tone would need far less than 384 kbit/s)."""
    ffmpeg, _ffprobe = engine.discover_tools()
    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                    f"testsrc2=s={width}x{height}:r=30:d={seconds}", "-f", "lavfi", "-i",
                    f"anoisesrc=d={seconds}:c=white:a=0.2:r=48000", "-f", "lavfi", "-i",
                    f"anoisesrc=d={seconds}:c=pink:a=0.2:r=48000:s=7", "-filter_complex",
                    "[1:a][2:a]join=inputs=2:channel_layout=stereo[a]", "-map", "0:v", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k",
                    "-shortest", str(path)], check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
    return path


def project_for(source: Path, *, width=320, height=180, duration_ms=2000) -> Project:
    editor = Editor(Project.new("Talk"))
    editor.project.width, editor.project.height, editor.project.fps = width, height, 30
    source_id = editor.add_source(engine.probe_media(source))
    editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=duration_ms)
    return editor.project


def streams(path: Path) -> list:
    _ffmpeg, ffprobe = engine.discover_tools()
    done = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                           "stream=codec_type,codec_name,profile,has_b_frames,sample_rate,channels,bit_rate",
                           "-of", "json", str(path)], capture_output=True, text=True, timeout=60,
                          creationflags=NO_WINDOW)
    return json.loads(done.stdout)["streams"]


def key_frames(path: Path) -> list:
    _ffmpeg, ffprobe = engine.discover_tools()
    done = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=flags",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60,
                          creationflags=NO_WINDOW)
    return [number for number, flags in enumerate(done.stdout.split()) if "K" in flags]


class _Verdict:
    status = "ok"


class _Policy:
    """The content policy's two calls export_work makes, without its model."""
    def warm(self):
        pass

    def check_file(self, *_args, **_kwargs):
        return _Verdict()


class _Render:
    """A stand-in for main_window.render_project: records each call's options; a hardware encode can be made to
    fail. Returns a path that does not exist (the content check and the audit then leave it alone)."""
    def __init__(self, *, fail_hardware=False, fail_always=False):
        self.calls, self.fail_hardware, self.fail_always = [], fail_hardware, fail_always

    def __call__(self, snapshot, destination, **options):
        self.calls.append(options)
        if self.fail_always or (self.fail_hardware and options.get("video_encoder")):
            raise MediaError("FFmpeg could not render: Error initializing the MFX video core")
        return None


def run_work(settings, *, render, encoder=None, progress=None, snapshot=None):
    import main_window
    snapshot = snapshot or Project.new("Talk")
    with patch("main_window.render_project", render):
        work, _sound_only = main_window.export_work(snapshot, Path("out.mp4"), settings, overwrite=False,
                                                    content_policy=_Policy(), encoder=encoder)
        work(threading.Event(), progress)
    return work


# ----------------------------------------------------------------------------- the engine's arguments
@unittest.skipUnless(HAS_FFMPEG, "FFmpeg needed")
class EngineArgumentTests(unittest.TestCase):
    """The FFmpeg command render_project builds (the render itself is replaced): without the new options every
    export's arguments are as before; a hardware encoder is used only for its own codec; overrides replace."""

    @classmethod
    def setUpClass(cls):
        cls._folder = tempfile.TemporaryDirectory(prefix="cutroom-hw-args-")
        cls.root = Path(cls._folder.name)
        cls.source = make_source(cls.root / "source.mp4")

    @classmethod
    def tearDownClass(cls):
        cls._folder.cleanup()

    def command(self, name="out.mp4", **options):
        captured = []

        def fake_run(command, _duration, _error_path, _cancel, _progress):
            captured.append(list(command))
            Path(command[-1]).write_bytes(b"x")

        with patch("media_engine._run_render", side_effect=fake_run):
            out = engine.render_project(project_for(self.source), self.root / name, overwrite=True, **options)
        out.unlink()
        return captured[0]

    def output_args(self, command):
        """The output's arguments, without the temporary file names (they differ on every render)."""
        return command[command.index("-map_metadata"):-1]

    def after(self, command, flag):
        return command[command.index(flag) + 1]

    def test_without_the_new_options_the_arguments_are_unchanged(self):
        h264 = self.command()
        start = h264.index("-c:v")
        self.assertEqual(h264[start:start + len(SOFTWARE_H264)], SOFTWARE_H264)
        self.assertEqual(self.after(h264, "-c:a"), "aac")
        self.assertEqual(self.after(h264, "-b:a"), engine.EXPORT_PRESETS["High"]["audio_bitrate"])
        hevc = self.command(video_codec="hevc")
        self.assertEqual(self.after(hevc, "-c:v"), "libx265")
        self.assertEqual(self.output_args(self.command(video_codec="hevc", video_encoder="h264_qsv")),
                         self.output_args(hevc), "An H.264 encoder is still ignored for H.265")
        self.assertEqual(self.after(self.command(video_encoder="h264_qsv"), "-c:v"), "h264_qsv",
                         "Preferences' H.264 hardware export as before")
        with self.assertRaises(MediaError):
            self.command(video_encoder="no_such_encoder")

    def test_a_hardware_encoder_is_used_only_for_its_own_codec(self):
        hevc = self.command(video_codec="hevc", video_encoder="hevc_qsv")
        start = hevc.index("-c:v")
        self.assertEqual(hevc[start:start + len(hardware.ENCODER_ARGS["hevc_qsv"])], hardware.ENCODER_ARGS["hevc_qsv"])
        self.assertNotIn("libx265", hevc)
        self.assertEqual(self.after(self.command(video_encoder="hevc_qsv"), "-c:v"), "libx264",
                         "An H.265 encoder never writes an H.264 export")
        self.assertEqual(self.after(self.command(video_encoder="av1_qsv"), "-c:v"), "libx264")
        prores = self.command("out.mov", video_codec="prores422hq", video_encoder="hevc_qsv")
        self.assertEqual(self.after(prores, "-c:v"), "prores_ks")

    def test_the_upload_masters_arguments_replace_the_presets(self):
        master = export_defaults.upload_master_args(320, 180, 30)
        command = self.command(video_args_override=master["video_args"], audio_args_override=master["audio_args"])
        start = command.index("-c:v")
        self.assertEqual(command[start:start + len(master["video_args"])], master["video_args"])
        audio = command.index("-c:a")
        self.assertEqual(command[audio:audio + len(master["audio_args"])], master["audio_args"])
        for flag, value in (("-color_primaries", "bt709"), ("-ar", "48000"), ("-ac", "2"), ("-movflags", "+faststart")):
            self.assertEqual(self.after(command, flag), value, flag)
        prores = self.command("out.mov", video_codec="prores422hq", video_args_override=master["video_args"],
                              audio_args_override=master["audio_args"])
        self.assertEqual((self.after(prores, "-c:v"), self.after(prores, "-c:a")), ("prores_ks", "pcm_s16le"),
                         "Not used for ProRes")


# ----------------------------------------------------------------------------- export_work's choices
class ExportWorkTests(unittest.TestCase):
    def test_neither_option_keeps_the_old_call(self):
        render = _Render()
        asked = []
        run_work({"range": "all", "codec": "h264", "true_peak_db": engine.LOUDNESS_TRUE_PEAK_DB, "fast_export": False,
                  "video_encoder": None, "upload_master": "off"}, render=render,
                 encoder=lambda cancel: asked.append(cancel) or None)
        self.assertEqual(len(render.calls), 1)
        call = render.calls[0]
        self.assertEqual(len(asked), 1, "Preferences' encoder is still asked")
        self.assertIsNone(call["video_encoder"])
        self.assertNotIn("video_args_override", call)
        self.assertNotIn("audio_args_override", call)
        self.assertEqual(call.get("true_peak_db", engine.LOUDNESS_TRUE_PEAK_DB), engine.LOUDNESS_TRUE_PEAK_DB)
        older = _Render()
        run_work({"range": "all", "codec": "hevc"}, render=older, encoder=lambda cancel: "h264_qsv")
        self.assertIsNone(older.calls[0]["video_encoder"], "H.265 without Fast export: software, as before")
        self.assertNotIn("true_peak_db", older.calls[0], "Older saved settings: the engine's default ceiling")

    def test_fast_export_passes_the_confirmed_encoder_for_h264_and_hevc(self):
        for codec, encoder in (("h264", "h264_qsv"), ("hevc", "hevc_qsv")):
            with self.subTest(codec=codec):
                render = _Render()
                run_work({"range": "all", "codec": codec, "fast_export": True, "video_encoder": encoder},
                         render=render, encoder=lambda cancel: self.fail("Fast export comes first"))
                self.assertEqual((render.calls[0]["video_encoder"], render.calls[0]["video_codec"]), (encoder, codec))

    def test_the_upload_master_passes_its_arguments_and_ceiling_in_software(self):
        render = _Render()
        snapshot = Project.new("Talk")
        run_work({"range": "all", "codec": "h264", "width": 1920, "height": 1080, "fps": 60,
                  "upload_master": "1080", "video_encoder": "h264_qsv", "loudness_target": -14.0,
                  "true_peak_db": export_defaults.UPLOAD_MASTER_TRUE_PEAK_DB},
                 render=render, encoder=lambda cancel: self.fail("The Upload master is software"), snapshot=snapshot)
        call = render.calls[0]
        master = export_defaults.upload_master_args(1920, 1080, 60)
        self.assertIsNone(call["video_encoder"])
        self.assertEqual((call["video_args_override"], call["audio_args_override"]),
                         (master["video_args"], master["audio_args"]))
        self.assertIn("12000k", call["video_args_override"], "1080p60: the table's 12 Mbit/s")
        self.assertEqual((call["true_peak_db"], call["loudness_target"]), (-1.5, -14.0))
        hevc = _Render()
        run_work({"range": "all", "codec": "hevc", "upload_master": "1080"}, render=hevc)
        self.assertNotIn("video_args_override", hevc.calls[0], "Only H.264 has an Upload master")

    def test_a_failed_hardware_encode_is_exported_once_more_in_software(self):
        import main_window
        render, said = _Render(fail_hardware=True), []
        work = run_work({"range": "all", "codec": "hevc", "video_encoder": "hevc_qsv"}, render=render,
                        progress=said.append)
        self.assertEqual([call["video_encoder"] for call in render.calls], ["hevc_qsv", None])
        self.assertEqual(render.calls[1]["video_codec"], "hevc")
        self.assertEqual(work.notes["fallback"], main_window.FAST_EXPORT_FALLBACK)
        self.assertEqual(main_window.FAST_EXPORT_FALLBACK,
                         "The graphics chip could not encode this; exported with the processor instead.")
        self.assertTrue(any("processor" in str(text) for text in said))
        preferences = _Render(fail_hardware=True)
        run_work({"range": "all", "codec": "h264"}, render=preferences, encoder=lambda cancel: "h264_qsv")
        self.assertEqual([call["video_encoder"] for call in preferences.calls], ["h264_qsv", None],
                         "Preferences' hardware export falls back too")

    def test_a_filter_graph_failure_is_not_rendered_again_in_software(self):
        """15 Nov: a faded title inside a composition broke the filter graph; the export rendered everything again
        with the processor, failed the same way and blamed the graphics chip."""
        import main_window
        log = ("FFmpeg could not finish the render.\n[Parsed_sendcmd_26 @ 0000023740616a40] Unknown flag "
               "'comp1_expr] colorchannelmixer@fx0_0 aa 0.5' in interval #0, command #0\r\n"
               "[AVFilterGraph @ 00000232bb3d0b80] Error initializing filters\r\nError : Invalid argument")

        def broken_graph(snapshot, destination, **options):
            broken_graph.calls.append(options)
            raise MediaError(log)
        broken_graph.calls = []
        said = []
        with self.assertRaises(MediaError) as caught:
            run_work({"range": "all", "codec": "h264", "fast_export": True, "video_encoder": "h264_nvenc"},
                     render=broken_graph, progress=said.append)
        self.assertEqual([call["video_encoder"] for call in broken_graph.calls], ["h264_nvenc"], "No software retry")
        self.assertTrue(str(caught.exception).startswith(main_window.FILTER_GRAPH_FAILED))
        self.assertIn("Unknown flag", str(caught.exception), "FFmpeg's own words follow")
        self.assertFalse(any("graphics chip could not encode" in str(text) for text in said))
        # An encoder's own failure still gets the software try (test above): its name is in FFmpeg's words.
        self.assertFalse(main_window.filter_graph_failed(
            "[h264_nvenc @ 01] OpenEncodeSessionEx failed\n[AVFilterGraph @ 02] Error initializing filters",
            "h264_nvenc"))

    def test_a_picture_too_small_for_nvenc_is_exported_in_software_with_a_plain_note(self):
        import main_window
        for settings, encoder in (({"fast_export": True, "video_encoder": "h264_nvenc"}, None),
                                  ({}, lambda cancel: "h264_nvenc")):  # Fast export, or Preferences' GPU export.
            with self.subTest(settings=settings):
                render = _Render()
                work = run_work(dict({"range": "all", "codec": "h264", "width": 64, "height": 36}, **settings),
                                render=render, encoder=encoder)
                self.assertEqual([call["video_encoder"] for call in render.calls], [None], "No failed try first")
                self.assertEqual(work.notes["fallback"], main_window.FAST_EXPORT_TOO_SMALL.format(
                    width=64, height=36, min_width=145, min_height=49))
                self.assertIn("too small for the graphics chip", work.notes["fallback"])
        hevc = _Render()
        run_work({"range": "all", "codec": "hevc", "width": 128, "height": 72, "video_encoder": "hevc_nvenc"},
                 render=hevc)
        self.assertIsNone(hevc.calls[0]["video_encoder"])
        big = _Render()
        work = run_work({"range": "all", "codec": "h264", "width": 1080, "height": 1920, "video_encoder": "h264_nvenc"},
                        render=big)
        self.assertEqual((big.calls[0]["video_encoder"], work.notes), ("h264_nvenc", {}))
        qsv = _Render()
        run_work({"range": "all", "codec": "h264", "width": 64, "height": 36, "video_encoder": "h264_qsv"}, render=qsv)
        self.assertEqual(qsv.calls[0]["video_encoder"], "h264_qsv", "Only NVENC's measured limits are kept")

    def test_no_second_try_for_software_failures_or_a_cancel(self):
        software = _Render(fail_always=True)
        with self.assertRaises(MediaError):
            run_work({"range": "all", "codec": "h264"}, render=software)
        self.assertEqual(len(software.calls), 1)
        twice = _Render(fail_always=True)
        with self.assertRaises(MediaError):
            run_work({"range": "all", "codec": "h264", "video_encoder": "h264_qsv"}, render=twice)
        self.assertEqual(len(twice.calls), 2, "Once more in software, then the error")

        def cancelled(_snapshot, _destination, **options):
            cancelled.calls += 1
            raise RenderCancelled("Render cancelled.")
        cancelled.calls = 0
        with self.assertRaises(RenderCancelled):
            run_work({"range": "all", "codec": "h264", "video_encoder": "h264_qsv"}, render=cancelled)
        self.assertEqual(cancelled.calls, 1, "A cancel is never retried")


# ----------------------------------------------------------------------------- real exports
@unittest.skipUnless(HAS_FFMPEG, "FFmpeg needed")
class RealExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._folder = tempfile.TemporaryDirectory(prefix="cutroom-hw-export-")
        cls.root = Path(cls._folder.name)
        cls.source = make_source(cls.root / "source.mp4", width=640, height=360)

    @classmethod
    def tearDownClass(cls):
        cls._folder.cleanup()

    def export(self, name, settings, *, spy=None):
        import main_window
        render = spy or main_window.render_project
        work, _sound_only = main_window.export_work(project_for(self.source, width=640, height=360),
                                                    self.root / name, dict({"range": "all"}, **settings),
                                                    overwrite=True, content_policy=_Policy())
        with patch("main_window.render_project", render):
            written = work(threading.Event(), None)
        return Path(written), work

    def test_fast_export_writes_the_hardware_encoders_codec(self):
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        record = hardware.probe(codecs=("h264", "hevc"))
        confirmed = {codec: hardware.confirmed_encoder(record, codec) for codec in ("h264", "hevc")}
        if not any(confirmed.values()):
            self.skipTest("No graphics-chip H.264 / H.265 encoder passed this PC's test: " + record["detail"])
        for codec, encoder in confirmed.items():
            if not encoder:
                continue
            with self.subTest(encoder=encoder):
                choice = export_defaults.fast_export_choice(record, codec)
                self.assertEqual(choice["encoder"], encoder)
                out, work = self.export(f"fast-{codec}.mp4", {"codec": codec, "fast_export": True,
                                                              "video_encoder": choice["encoder"]})
                self.assertEqual(work.notes, {}, "The graphics chip encoded it (no software fallback)")
                video = [s for s in streams(out) if s["codec_type"] == "video"][0]
                self.assertEqual(video["codec_name"], codec)
                self.assertTrue(key_frames(out), "A playable stream starts with a key frame")
                software = b"x264 - core" if codec == "h264" else b"x265 (build"
                self.assertNotIn(software, out.read_bytes(), "Not the software encoder")

    def test_nvenc_writes_the_exact_size_of_a_vertical_export(self):
        """GPUFX's pitfall (15 Nov 2026): NVENC fed from graphics-card frames wrote a 1088-wide file. Cutroom feeds it
        frames from memory; a 1080 x 1920 Short must come out 1080 x 1920 (1080 is not a multiple of 16)."""
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        record = hardware.probe(codecs=("h264", "hevc"))
        nvenc = [(codec, name) for codec, name in (("h264", "h264_nvenc"), ("hevc", "hevc_nvenc"))
                 if export_defaults._passed(record, codec, name)]
        if not nvenc:
            self.skipTest("NVENC did not pass this PC's test: " + record["detail"])
        source = make_source(self.root / "upright.mp4", width=1080, height=1920, seconds=1)
        import main_window
        for codec, name in nvenc:
            with self.subTest(encoder=name):
                out = self.root / f"upright-{codec}.mp4"
                work, _sound_only = main_window.export_work(
                    project_for(source, width=1080, height=1920, duration_ms=1000), out,
                    {"range": "all", "codec": codec, "fast_export": True, "video_encoder": name,
                     "width": 1080, "height": 1920}, overwrite=True, content_policy=_Policy())
                work(threading.Event(), None)
                self.assertEqual(work.notes, {}, "The graphics card encoded it")
                _ffmpeg, ffprobe = engine.discover_tools()
                done = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                                       "stream=codec_name,width,height", "-of", "json", str(out)],
                                      capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
                video = json.loads(done.stdout)["streams"][0]
                self.assertEqual((video["codec_name"], video["width"], video["height"]), (codec, 1080, 1920))

    def test_a_real_nvenc_failure_is_exported_once_more_in_software(self):
        """Any NVENC failure during an export (here its smallest-picture limit, with the size check switched off)
        is exported once more with the processor and said plainly."""
        import main_window
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        record = hardware.probe(codecs=("h264",))
        if not export_defaults._passed(record, "h264", "h264_nvenc"):
            self.skipTest("NVENC did not pass this PC's test: " + record["detail"])
        calls, original = [], main_window.render_project

        def spy(*args, **options):
            calls.append(options.get("video_encoder"))
            return original(*args, **options)
        with patch.object(hardware, "fits", return_value=True):
            out, work = self.export("nvenc-too-small.mp4", {"codec": "h264", "fast_export": True,
                                                            "video_encoder": "h264_nvenc", "width": 64,
                                                            "height": 36}, spy=spy)
        self.assertEqual(calls, ["h264_nvenc", None], "Once with the card, once in software")
        self.assertEqual(work.notes["fallback"], main_window.FAST_EXPORT_FALLBACK)
        self.assertIn(b"x264 - core", out.read_bytes()[:400000], "The software encoder wrote it")

    def test_the_upload_master_has_the_tables_settings(self):
        out, work = self.export("master.mp4", {"codec": "h264", "upload_master": "1080", "width": 640,
                                               "height": 360, "fps": 30, "loudness_target": -14.0,
                                               "true_peak_db": export_defaults.UPLOAD_MASTER_TRUE_PEAK_DB})
        found = streams(out)
        video = [s for s in found if s["codec_type"] == "video"][0]
        audio = [s for s in found if s["codec_type"] == "audio"][0]
        self.assertEqual((video["codec_name"], video["profile"]), ("h264", "High"))
        self.assertGreaterEqual(int(video["has_b_frames"]), 1)
        self.assertEqual((audio["codec_name"], audio["profile"], audio["sample_rate"], audio["channels"]),
                         ("aac", "LC", "48000", 2))
        self.assertGreater(int(audio["bit_rate"]), 300_000, "AAC at 384 kbit/s")
        master = export_defaults.upload_master_args(640, 360, 30)
        self.assertEqual(key_frames(out), [0, 15, 30, 45], "A key frame every half second (GOP 15 at 30 fps)")
        # x264 writes its settings into the stream: the table's bitrate, GOP, B-frames, CABAC and a closed GOP.
        options = re.search(rb"x264 - core .*? options: ([^\x00]*)", out.read_bytes()).group(1).decode()
        settings = dict(item.split("=", 1) for item in options.split() if "=" in item)
        kbps = int(round(master["bitrate_mbps"] * 1000))
        self.assertEqual((settings["rc"], settings["bitrate"]), ("abr", str(kbps)), settings)
        self.assertEqual((settings["vbv_maxrate"], settings["vbv_bufsize"]), (str(int(kbps * 1.5)), str(kbps * 2)))
        # x264 holds keyint_min at most keyint / 2 + 1 (8 here); the key frames above show the fixed GOP.
        self.assertEqual(settings["keyint"], "15")
        self.assertEqual((settings["bframes"], settings["cabac"], settings["open_gop"]), ("2", "1", "0"))
        loudness = work.loudness
        self.assertEqual((loudness["target_lufs"], loudness["true_peak_dbtp"]), (-14.0, -1.5))
        self.assertLessEqual(engine.analyze_loudness(out)["peak_dbfs"], -1.5 + 0.3)

    def test_a_failing_hardware_encoder_falls_back_to_software_once(self):
        import main_window
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        record = hardware.probe(codecs=("h264",))
        failing = next((name for name in hardware.ENCODER_ARGS if hardware.codec_of(name) == "h264"
                        and hardware.confirmed_encoder({"tested": [r for r in record["tested"]
                                                                   if r["encoder"] == name]}, "h264") is None), None)
        if failing is None:
            self.skipTest("Every H.264 hardware encoder works on this PC; none can be made to fail")
        calls, original = [], main_window.render_project

        def spy(*args, **options):
            calls.append(options.get("video_encoder"))
            return original(*args, **options)
        out, work = self.export("fallback.mp4", {"codec": "h264", "fast_export": True, "video_encoder": failing},
                                spy=spy)
        self.assertEqual(calls, [failing, None], f"Once with the chip ({failing}), once in software")
        self.assertEqual(work.notes["fallback"], main_window.FAST_EXPORT_FALLBACK)
        self.assertEqual([s["codec_name"] for s in streams(out) if s["codec_type"] == "video"], ["h264"])
        self.assertIn(b"x264 - core", out.read_bytes()[:400000], "The software encoder wrote it")


# ----------------------------------------------------------------------------- the window
class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-hw-window-")
        self.root = Path(self._folder.name)
        self.addCleanup(self._folder.cleanup)

    def window(self, data):
        import main_window
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)

        def close():
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()
        self.addCleanup(close)
        return window

    def test_a_retired_saved_model_is_replaced_at_start_up_with_a_status_line(self):
        data = self.root / "appdata"
        path = data / "ai" / "settings.json"
        path.parent.mkdir(parents=True)
        saved = {"tasks": {"plan": {"provider": "local", "model": "", "endpoint": ""},
                           "thumbnails": {"provider": "gemini", "model": "imagen-4", "endpoint": ""}}}
        path.write_text(json.dumps(saved), encoding="utf-8")
        expected, sentences = model_catalog.migrate_choices(saved)
        self.assertTrue(sentences, "imagen-4 stopped working on 17 August 2026")
        window = self.window(data)
        self.assertEqual(window.model_migration_messages, sentences)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), expected, "Replaced in the file")
        self.assertNotEqual(expected["tasks"]["thumbnails"]["model"], "imagen-4")
        self.app.processEvents()
        self.assertIn("imagen-4", window.statusBar().currentMessage())
        again = self.window(data)
        self.assertEqual(again.model_migration_messages, [], "Once: the file no longer names it")

    def test_a_damaged_settings_file_never_stops_the_start_up(self):
        data = self.root / "appdata"
        (data / "ai").mkdir(parents=True)
        (data / "ai" / "settings.json").write_text("{ damaged", encoding="utf-8")
        with patch("model_catalog.migrate_settings_file", side_effect=RuntimeError("table broken")):
            window = self.window(data)
        self.assertEqual(window.model_migration_messages, [])

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg needed (a clip on the timeline)")
    def test_export_media_reads_the_saved_encoder_record(self):
        from tests.test_hardware_encoders import RECORD_OK
        data = self.root / "appdata"
        window = self.window(data)
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        self.assertIsNone(window._hardware_record(), "Nothing tested: software")
        hardware.save_record(data / hardware.RECORD_NAME, RECORD_OK)
        record = window._hardware_record()
        self.assertEqual(hardware.confirmed_encoder(record, "hevc"), "hevc_qsv", "An earlier session's test counts")
        # This session's test is newer: its rows win over the saved ones.
        hardware._rows["hevc_qsv"] = {"encoder": "hevc_qsv", "codec": "hevc", "ok": False, "detail": "driver changed",
                                      "elapsed_ms": 1}
        merged = window._hardware_record()
        self.assertIsNone(hardware.confirmed_encoder(merged, "hevc"))
        self.assertEqual(hardware.confirmed_encoder(merged, "h264"), "h264_qsv")
        hardware.reset_for_tests()
        source = make_source(self.root / "clip.mp4")
        source_id = window.editor.add_source(engine.probe_media(source))
        window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        made = []

        class FakeDialog:
            def __init__(self, *args, **kwargs):
                made.append(kwargs)

            def exec(self):
                return QDialog.DialogCode.Rejected
        with patch("main_window.ExportDialog", FakeDialog):
            window.export_mp4()
            window.queue_export()
        self.assertEqual(len(made), 2)
        for kwargs in made:
            self.assertEqual(hardware.confirmed_encoder(kwargs["hardware_record"], "hevc"), "hevc_qsv")

    @unittest.skipUnless(HAS_FFMPEG, "FFmpeg needed (a clip on the timeline)")
    def test_export_media_and_direct_final_export_start_with_nvenc_where_this_pc_confirmed_it(self):
        """Task HW (15 Nov 2026): with NVENC confirmed by this PC's test, Export Media starts with Fast export
        ticked (nothing remembered for the project) and Direct Final Export encodes with it; Preferences' GPU Off
        keeps both in software; a remembered choice stays."""
        from tests.test_hardware_encoders import RECORD_NVENC
        data = self.root / "appdata"
        window = self.window(data)
        hardware.reset_for_tests()
        self.addCleanup(hardware.reset_for_tests)
        hardware.save_record(data / hardware.RECORD_NAME, RECORD_NVENC)
        source_id = window.editor.add_source(engine.probe_media(make_source(self.root / "clip.mp4")))
        window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        made = []

        class FakeDialog:
            def __init__(self, *args, **kwargs):
                made.append(kwargs)

            def exec(self):
                return QDialog.DialogCode.Rejected

        class Stop(Exception):
            pass
        with patch("main_window.ExportDialog", FakeDialog):
            window.export_mp4()
            window.queue_export()
            window.preferences.gpu_mode = "off"
            window.export_mp4()
            window.preferences.gpu_mode = "auto"
            window._export_settings = {"codec": "h264", "fast_export": False, "owner": window._export_owner()}
            window.export_mp4()
        self.assertEqual([kwargs["initial"] for kwargs in made[:3]], [{"fast_export": True}, {"fast_export": True},
                                                                      None])
        self.assertEqual(made[3]["initial"]["fast_export"], False, "The owner's own choice is remembered")
        window._export_settings = {}
        for mode, expected in (("auto", "h264_nvenc"), ("off", None)):
            window.preferences.gpu_mode = mode
            with patch.object(export_defaults, "direct_settings", side_effect=Stop) as direct, \
                    self.assertRaises(Stop):
                window.export_direct("Complete Edit")
            record = direct.call_args.kwargs["hardware_record"]
            self.assertEqual(export_defaults.direct_settings(Project.new("T"), self.root / "T.cutroom.json",
                                                             hardware_record=record)["video_encoder"], expected, mode)

    def test_the_status_line_says_when_software_exported_after_the_chip_failed(self):
        import main_window
        window = self.window(self.root / "appdata")
        render = _Render(fail_hardware=True)
        window._start_job = lambda work, done, label, kind: done(work(None, None))
        window._export_settings = {"range": "all", "codec": "hevc", "fast_export": True, "video_encoder": "hevc_qsv"}
        window._last_export = (Project.new("Talk"), self.root / "w.mp4", False)
        with patch("main_window.render_project", render):
            window._render_export()
        self.assertEqual([call["video_encoder"] for call in render.calls], ["hevc_qsv", None])
        self.assertIn(main_window.FAST_EXPORT_FALLBACK, window.statusBar().currentMessage())
        plain = _Render()
        window._export_settings = {"range": "all", "codec": "h264"}
        window._export_encoder = lambda cancel: None
        with patch("main_window.render_project", plain):
            window._render_export()
        self.assertNotIn("graphics chip", window.statusBar().currentMessage())


if __name__ == "__main__":
    unittest.main()
