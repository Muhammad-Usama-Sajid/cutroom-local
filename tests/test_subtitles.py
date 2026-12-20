"""Sidecar caption roundtrips and EBU R128 loudness analysis of real renders."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from main_window import MainWindow
from media_engine import analyze_loudness
from project import Editor, Project
from subtitles import (
    _timestamp, markers_to_sidecar, parse_sidecar, sidecar_format, sidecar_statistics,
)


SRT_TEXT = (
    "1\n00:00:01,000 --> 00:00:03,500\nHello timeline\n\n"
    "2\n00:00:04,000 --> 00:00:06,250\nSecond cue text here\n\n"
)


class SidecarDataTests(unittest.TestCase):
    def test_parse_srt_and_vtt(self):
        cues = parse_sidecar(SRT_TEXT)
        self.assertEqual(cues[0], (1000, 3500, "Hello timeline"))
        self.assertEqual(cues[1], (4000, 6250, "Second cue text here"))
        self.assertEqual(sidecar_format(SRT_TEXT), "srt")
        self.assertEqual(sidecar_format("WEBVTT\n\n00:00.000 --> 00:01.000\nx"), "vtt")
        # VTT timestamps may omit hours and use a dot separator.
        cues = parse_sidecar("WEBVTT\n\n00:00.000 --> 00:01.500\nCaption")
        self.assertEqual(cues, [(0, 1500, "Caption")])

    def test_timestamps(self):
        self.assertEqual(_timestamp(3_723_456, ","), "01:02:03,456")
        self.assertEqual(_timestamp(0, "."), "00:00:00.000")
        text = ("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nOne\n\n"
                "00:00:02.000 --> 00:00:03.000\nTwo\n\n")
        self.assertEqual([c[:2] for c in parse_sidecar(text)], [(1000, 2000), (2000, 3000)])

    def test_invalid_sidecars_are_rejected(self):
        for bad in (
            "", "not a sidecar",
            "1\n00:00:04,000 --> 00:00:03,000\nbackwards\n\n",
            "1\n00:00:01,000 --> 00:00:02,000\n\n\n",
            "1\n00:00:61,000 --> 00:00:02,000\nbad minutes\n\n",
        ):
            with self.assertRaises(ValueError, msg=bad[:40]):
                parse_sidecar(bad)

    def test_markers_export_to_srt_and_vtt(self):
        project, editor = Project.new("Captions"), None
        editor = Editor(project)
        editor.add_marker(1000, "First caption")
        editor.add_marker(2500, "Second")
        editor.add_marker(7500, "Third past end")
        srt = markers_to_sidecar(editor.project, "srt")
        cues = parse_sidecar(srt)
        self.assertEqual([c[0] for c in cues], [1000, 2500, 7500])
        self.assertEqual(cues[0][1], 2500)  # the next marker closes each cue
        self.assertEqual(cues[1][1], 7500)
        self.assertGreaterEqual(cues[2][1], 8500)  # past project end gets a 1 s tail
        vtt = markers_to_sidecar(editor.project, "vtt")
        self.assertTrue(vtt.startswith("WEBVTT"))
        self.assertIn("00:00:01.000 --> 00:00:02.500", vtt)
        self.assertEqual(sidecar_statistics(cues)["count"], 3)
        with self.assertRaises(ValueError):
            markers_to_sidecar(Project.new("Empty"), "srt")

    def test_import_sidecar_as_one_undoable_edit(self):
        editor = Editor(Project.new("Captions"))
        editor.add_markers_from_cues(parse_sidecar(SRT_TEXT))
        self.assertEqual(len(editor.project.markers), 2)
        self.assertEqual({m.name for m in editor.project.markers},
                         {"Hello timeline", "Second cue text here"})
        editor.undo()
        self.assertEqual(len(editor.project.markers), 0)
        with self.assertRaises(ValueError):
            editor.add_markers_from_cues([])
        with self.assertRaises(ValueError):
            editor.add_markers_from_cues([(10 ** 9, 0, "Beyond range")])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "Existing FFmpeg and ffprobe are required")
class LoudnessEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_loudness_")
        ffmpeg = shutil.which("ffmpeg")
        cls.tone = Path(cls.fixtures.name) / "tone.mp4"
        cls.silent = Path(cls.fixtures.name) / "silent.mp4"
        video = "color=c=black:s=160x90:r=10:d=2"
        for name, audio in (
            (cls.tone, "sine=frequency=440:sample_rate=48000:duration=2"),
            (cls.silent, "anullsrc=sample_rate=48000:channel_layout=stereo"),
        ):
            subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
                 "-f", "lavfi", "-i", video, "-f", "lavfi", "-i", audio,
                 "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-shortest", str(name)],
                check=True, capture_output=True, timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def test_tone_reports_r128_summary(self):
        report = analyze_loudness(self.tone)
        self.assertEqual(report["unit"], "EBU R128")
        self.assertTrue(-24.0 <= report["integrated_lufs"] <= 0.0,
                        f"unexpected I: {report['integrated_lufs']}")
        self.assertTrue(0.0 <= report["loudness_range_lu"] <= 40.0)
        self.assertTrue(-70.0 <= report["peak_dbfs"] <= 0.0)

    def test_silence_analysis_still_reports(self):
        report = analyze_loudness(self.silent)
        self.assertLess(report["integrated_lufs"], -10.0)
    def test_no_audio_stream_is_reported(self):
        media = Path(self.fixtures.name) / "video-only.mp4"
        ffmpeg = shutil.which("ffmpeg")
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=gray:s=160x90:r=10:d=0.5",
             "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
             str(media)],
            check=True, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        with self.assertRaises(ValueError):
            analyze_loudness(media)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "Existing FFmpeg and ffprobe are required")
class SidecarUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_sidecar_media_")
        cls.tone = Path(cls.fixtures.name) / "tone.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
             "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.tone)],
            check=True, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_sidecar_ui_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window.show()
        self.app.processEvents()
        self.window._error = Mock()
        self.information = Mock()
        self.information_patch = patch.object(QMessageBox, "information", self.information)
        self.information_patch.start()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        if self.window.job:
            self.window.job.cancel()
            deadline = time.monotonic() + 30
            while self.window.job and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(5)
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.information_patch.stop()
        self.temporary.cleanup()

    def wait_idle(self):
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def add_timeline_clip(self):
        self.window.import_files([self.tone])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        clip_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(clip_id)
        self.app.processEvents()

    def test_export_import_sidecar_roundtrip(self):
        self.add_timeline_clip()
        self.window._edit(lambda: self.window.editor.add_marker(500, "Marker one"))
        self.window._edit(lambda: self.window.editor.add_marker(1500, "Marker two"))
        output = self.root / "captions.srt"
        with patch.object(QFileDialog, "getSaveFileName",
                          return_value=(str(output), self.window.SIDECAR_FILTER)):
            self.window.export_sidecar("srt")
        self.assertTrue(output.is_file())
        cues = parse_sidecar(output.read_text(encoding="utf-8"))
        self.assertEqual([(c[0], c[2]) for c in cues], [(500, "Marker one"), (1500, "Marker two")])

        revision = self.window.editor.revision
        sidecar = self.root / "import.vtt"
        sidecar.write_text(
            "WEBVTT\n\n00:00:02.000 --> 00:00:03.000\nImported cue\n\n", encoding="utf-8"
        )
        with patch.object(QFileDialog, "getOpenFileName",
                          return_value=(str(sidecar), self.window.SIDECAR_FILTER)):
            self.window.import_sidecar()
        self.assertEqual(len(self.window.editor.project.markers), 3)
        self.assertEqual(self.window.editor.revision, revision + 1)
        self.assertIn("Imported 1 caption cues", self.window.statusBar().currentMessage())
        self.window._edit(self.window.editor.undo)
        self.assertEqual(len(self.window.editor.project.markers), 2)
        self.window._error.assert_not_called()

    def test_export_declined_or_empty_project_keeps_status(self):
        with patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            self.window.export_sidecar("srt")
        self.status_note = self.window.statusBar().currentMessage()
        self.assertEqual(self.window._error.call_count, 0)

    def test_analyze_reports_loudness_dialog_without_job_error(self):
        self.add_timeline_clip()
        self.window.analyze_audio_levels()
        self.assertIsNotNone(self.window.job)
        self.wait_idle()
        self.assertEqual(self.information.call_count, 1)
        title = self.information.call_args.args[1]
        self.assertEqual(title, "Audio Levels")
        message = self.information.call_args.args[2]
        self.assertIn("Integrated loudness", message)
        self.assertEqual(self.window._error.call_count, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
