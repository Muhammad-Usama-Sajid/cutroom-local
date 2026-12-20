"""Rational-rate persistence, rendered timing and bounded real probe lifecycle."""
from copy import deepcopy
from fractions import Fraction
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication

from export_dialog import ExportDialog
from frame_rate import canonical_rate, frame_rate
import media_engine as engine
from project import Clip, Editor, Project
from project_store import load_project, save_project


class TimingSafetyTests(unittest.TestCase):
    def test_legacy_rates_and_rational_project_roundtrip(self):
        project = Project.new()
        for schema in (1, 2):
            old = project.to_dict()
            old["schema_version"] = schema
            loaded = Project.from_dict(old)
            self.assertEqual(loaded.fps, 30)
            self.assertEqual(loaded.frame_rate, Fraction(30))
        editor = Editor(project)
        for value in ("30000/1001", "24000/1001"):
            editor.set_sequence_settings(width=1920, height=1080, fps=value)
            self.assertEqual(Project.from_dict(editor.project.to_dict()).frame_rate, Fraction(value))
            editor.undo()
            self.assertEqual(editor.project.fps, 30)
            editor.redo()
            self.assertEqual(editor.project.fps, value)
            editor.undo()
        for value in (True, 29.97, "29.97", "1/0", "30000/0", "9999999/1", "240000/1001"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                frame_rate(value)
        self.assertEqual(canonical_rate("60/2"), 30)
        # Integer UI milliseconds remain the existing clock; rate arithmetic
        # is exact and does not accumulate rounded frame-step intervals.
        project.fps = "30000/1001"
        project.clips = [Clip("long", "not-rendered", "v1", 0, 0, 3_600_000)]
        self.assertEqual(engine.sequence_frame_time(project, 3_599_000), 3_598_995)

    def test_real_inflight_probe_cancellation_and_timeout_reap_pipes(self):
        for cancel_it in (True, False):
            cancel = threading.Event()
            started = threading.Event()
            processes = []
            real_popen = subprocess.Popen
            def start(*args, **kwargs):
                process = real_popen(*args, **kwargs)
                processes.append(process)
                started.set()
                return process
            timer = threading.Thread(target=lambda: (started.wait(3), time.sleep(.15), cancel.set())) if cancel_it else None
            if timer:
                timer.start()
            before = time.monotonic()
            with patch("media_engine.subprocess.Popen", side_effect=start):
                with self.assertRaises(engine.RenderCancelled if cancel_it else engine.MediaError):
                    # Fills BOTH pipes beyond their buffers before waiting.
                    engine._run_probe([sys.executable, "-c",
                        "import os,time; os.write(1,b'x'*100000); os.write(2,b'y'*100000); time.sleep(30)"],
                        cancel_event=cancel, timeout=10 if cancel_it else .2)
            if timer:
                timer.join(3)
            self.assertLess(time.monotonic() - before, 3)
            self.assertIsNotNone(processes[0].poll())
            self.assertTrue(processes[0].stdout.closed)
            self.assertTrue(processes[0].stderr.closed)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_real_ffprobe_inflight_cancellation(self):
        cancel = threading.Event()
        timer = threading.Timer(.2, cancel.set)
        before = time.monotonic()
        timer.start()
        try:
            with self.assertRaises(engine.RenderCancelled):
                engine._run_probe([shutil.which("ffprobe"), "-v", "error", "-f", "lavfi", "-i",
                    "testsrc2=s=64x64:r=30,realtime", "-show_entries", "frame=pts", "-of", "csv"],
                    cancel_event=cancel)
        finally:
            timer.cancel()
        self.assertLess(time.monotonic() - before, 3)

    @unittest.skipUnless(shutil.which("ffmpeg"), "Existing FFmpeg required")
    def test_fractional_export_rate_and_timed_flash_audio_markers(self):
        app = QApplication.instance() or QApplication([])
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        def tool(args):
            return subprocess.run([shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", *args],
                                  capture_output=True, check=True, timeout=45, creationflags=flags).stdout
        duration = getattr(self, "duration_seconds", 6)
        markers = (.2, duration/2, duration-.3)
        cut_ms = duration*500
        with tempfile.TemporaryDirectory(prefix="cutroom-timing-") as directory:
            root = Path(directory)
            for rate, vfr in (("30000/1001", False), ("24000/1001", False), ("30000/1001", True)):
                stem = rate.replace("/", "-") + ("-vfr" if vfr else "")
                source = root / (stem + ".mkv")
                # Default six seconds; the benchmark can reuse this exact
                # fixture/check at longer durations without another time model.
                video_events = "+".join(f"between(t,{m},{m+.1})" for m in markers)
                audio_events = "+".join(f"between(t\\,{m}\\,{m+.1})" for m in markers)
                tool(["-f", "lavfi", "-i", f"color=black:s=96x64:r={rate}:d={duration},drawbox=c=white:t=fill:enable='{video_events}'",
                      "-f", "lavfi", "-i", f"aevalsrc=if({audio_events}\\,0.2*sin(2*PI*440*t)\\,0):s=48000:d={duration}",
                      *(["-vf", "select=not(eq(mod(n\\,5)\\,1))", "-fps_mode", "vfr"] if vfr else []),
                      "-c:v", "ffv1", "-c:a", "pcm_s16le", str(source)])
                project = Project.new()
                project.width, project.height, project.fps = 96, 64, rate
                project.sources = [engine.probe_media(source)]
                project.sources[0].protected_ranges = [[cut_ms-50, cut_ms+100]]
                project.clips = [Clip("first", project.sources[0].id, "v1", 0, 0, cut_ms),
                                 Clip("second", project.sources[0].id, "v1", cut_ms, cut_ms, cut_ms)]
                saved = root / "rate.cutroom"
                save_project(project, saved)
                project = load_project(saved)
                output = engine.render_project(project, root / (stem + ".mp4"))
                metadata = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=avg_frame_rate", "-of", "json", str(output)],
                    capture_output=True, check=True, timeout=10, creationflags=flags)
                self.assertEqual(Fraction(json.loads(metadata.stdout)["streams"][0]["avg_frame_rate"]), Fraction(rate))
                pixels = tool(["-i", str(output), "-an", "-vf", "scale=1:1", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"])
                import array
                audio = array.array("f", tool(["-i", str(output), "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "pipe:1"]))
                # VFR intentionally drops frames, including a flash's first
                # frame. Measure added mapping error against ACTUAL source PTS
                # and audible onset, not the ideal lavfi event time that no
                # longer exists in that input. Keep the dropped-frame case.
                source_metadata = subprocess.run([shutil.which("ffprobe"), "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "frame=best_effort_timestamp_time", "-of", "json", str(source)],
                    capture_output=True, check=True, timeout=10, creationflags=flags)
                source_pts = [float(frame["best_effort_timestamp_time"]) for frame in json.loads(source_metadata.stdout)["frames"]]
                source_pixels = tool(["-i", str(source), "-an", "-vf", "scale=1:1", "-pix_fmt", "gray",
                    "-fps_mode", "passthrough", "-f", "rawvideo", "pipe:1"])
                self.assertEqual(len(source_pts), len(source_pixels))
                source_audio = array.array("f", tool(["-i", str(source), "-vn", "-ac", "1", "-ar", "48000", "-f", "f32le", "pipe:1"]))
                if vfr:
                    self.assertGreater(len({round(b-a, 3) for a,b in zip(source_pts, source_pts[1:])}), 1)
                errors, raw_errors, input_offsets = [], [], []
                for marker in markers:
                    picture_time = min((i / float(Fraction(rate)) for i, value in enumerate(pixels)
                                        if value > 150 and abs(i/float(Fraction(rate)) - marker) < .15), key=lambda t: abs(t-marker))
                    begin, end = round((marker-.1)*48000), round((marker+.1)*48000)
                    sound_time = next(i/48000 for i in range(begin, end) if abs(audio[i]) > .05)
                    source_picture_time = min((pts for pts,value in zip(source_pts, source_pixels)
                        if value > 150 and abs(pts-marker) < .15), key=lambda t: abs(t-marker))
                    source_sound_time = next(i/48000 for i in range(begin, end) if abs(source_audio[i]) > .05)
                    input_offset = source_picture_time-source_sound_time
                    input_offsets.append(input_offset)
                    raw_errors.append(abs(picture_time-sound_time))
                    errors.append(abs((picture_time-sound_time)-input_offset))
                self.assertLessEqual(max(errors), 1/float(Fraction(rate)) + .001)
                dialog = ExportDialog(project)
                self.assertEqual(dialog.settings()["fps"], rate)
                dialog.deleteLater()
                app.processEvents()
                print("FRACTIONAL_SYNC", json.dumps({"rate": rate, "vfr_source": vfr, "duration_s": duration,
                    "mapping_errors_ms": [round(error*1000, 3) for error in errors],
                    "source_av_offsets_ms": [round(error*1000, 3) for error in input_offsets],
                    "output_av_offsets_abs_ms": [round(error*1000, 3) for error in raw_errors]}), flush=True)


if __name__ == "__main__":
    unittest.main()
