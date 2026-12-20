"""Selected-range export (Timeline In/Out) and H.265 export choice."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import media_engine as engine
from export_dialog import ExportDialog
from project import Clip, Project
from render_ranges import FrameRange


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
                          "-of", "json", str(path)], check=True, capture_output=True, text=True,
                         timeout=60, **engine._process_options()).stdout
    return {s["codec_type"]: float(s["duration"]) for s in json.loads(out)["streams"]}


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class RangeExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-range-export-")
        cls.root = Path(cls.directory.name)
        for name, color, freq in (("a", "red", 300), ("b", "blue", 600), ("c", "0x00ff00", 900)):
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error",
                            "-f", "lavfi", "-i", f"color=c={color}:s=64x36:r=30:d=1",
                            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration=1",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                            str(cls.root / f"{name}.mp4")],
                           check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / f"{n}.mp4") for n in "abc"]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip(f"clip-{i}", s.id, video, i * 1000, 0, 1000) for i, s in enumerate(project.sources)]
        project.timeline_in_ms, project.timeline_out_ms = 1000, 2000
        return project

    def test_engine_exports_only_the_in_out_frames_with_sound(self):
        project = self.project()
        window = FrameRange.from_ms(project, project.timeline_in_ms, project.timeline_out_ms)
        self.assertEqual((window.first, window.stop), (30, 60))
        output = engine.render_project(project, self.root / "range.mp4", frame_window=(window.first, window.stop))
        durations = probe(output)
        self.assertAlmostEqual(durations["video"], 1.0, delta=0.05)
        self.assertAlmostEqual(durations["audio"], 1.0, delta=0.06)
        for at in ("0.1", "0.9"):
            still = self.root / f"still-{at}.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", at, "-i", str(output), "-frames:v", "1",
                            str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
            color = QImage(str(still)).pixelColor(32, 18)
            self.assertGreater(color.blue(), 200, f"Only the blue middle clip is exported (t={at})")
            self.assertLess(max(color.red(), color.green()), 40)

    def test_hevc_export_is_tagged_decodes_and_matches_h264(self):
        project = self.project()
        hevc = engine.render_project(project, self.root / "hevc.mp4", video_codec="hevc", quality="Standard")
        h264 = engine.render_project(project, self.root / "h264.mp4", quality="Standard")
        def info(path):
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=codec_name,codec_tag_string,pix_fmt", "-of", "json", str(path)],
                                 check=True, capture_output=True, text=True, timeout=60,
                                 **engine._process_options()).stdout
            return json.loads(out)["streams"][0]
        self.assertEqual(info(hevc)["codec_name"], "hevc")
        self.assertEqual(info(hevc)["codec_tag_string"], "hvc1", "Plays in Windows Films & TV / QuickTime")
        self.assertEqual(info(hevc)["pix_fmt"], "yuv420p")
        self.assertEqual(info(h264)["codec_name"], "h264", "Default stays H.264")
        self.assertAlmostEqual(probe(hevc)["video"], probe(h264)["video"], delta=0.04)
        self.assertAlmostEqual(probe(hevc)["audio"], probe(h264)["audio"], delta=0.04)
        for at in ("0.5", "1.5", "2.5"):
            colors = []
            for path in (hevc, h264):
                still = self.root / f"{path.stem}-{at}.png"
                subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", at, "-i", str(path), "-frames:v", "1",
                                str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
                c = QImage(str(still)).pixelColor(32, 18)
                colors.append((c.red(), c.green(), c.blue()))
            self.assertLessEqual(max(abs(a - b) for a, b in zip(*colors)), 6, (at, colors))
        with self.assertRaises(engine.MediaError):
            engine.render_project(project, self.root / "bad.mp4", video_codec="vp9")
        vertical = engine.render_project(project, self.root / "vertical.mp4", width=36, height=64)
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                              "-of", "csv=p=0", str(vertical)], check=True, capture_output=True, text=True,
                             timeout=60, **engine._process_options()).stdout.strip()
        self.assertEqual(out, "36,64", "Vertical preset size renders (16:9 picture fitted, padded)")

    def test_dialog_offers_range_only_when_marked_and_window_passes_frames(self):
        project = self.project()
        dialog = ExportDialog(project)
        self.assertEqual(dialog.range_combo.count(), 2)
        self.assertEqual(dialog.settings()["range"], "all", "Whole timeline stays the default")
        self.assertEqual(dialog.settings()["codec"], "h264", "H.264 stays the default")
        dialog.codec_combo.setCurrentIndex(1)
        self.assertEqual(dialog.settings()["codec"], "hevc")
        self.assertIn("H.265", dialog.format_label.text())
        dialog.target_combo.setCurrentText("Vertical 1080x1920 (Shorts / Reels / TikTok)")
        values = dialog.settings()
        self.assertEqual((values["width"], values["height"], values["codec"], values["quality"]), (1080, 1920, "h264", "High"))
        dialog.target_combo.setCurrentText("Archive master (H.265, sequence size)")
        values = dialog.settings()
        self.assertEqual((values["width"], values["height"], values["codec"]), (project.width, project.height, "hevc"))
        dialog.target_combo.setCurrentText("Small review copy 720p")
        self.assertEqual((dialog.settings()["width"], dialog.settings()["quality"]), (1280, "Small File"))
        dialog.range_combo.setCurrentIndex(1)
        self.assertEqual(dialog.settings()["range"], "in-out")
        remembered = ExportDialog(project, initial=dialog.settings())
        self.assertEqual(remembered.settings()["range"], "in-out")
        project.timeline_in_ms, project.timeline_out_ms = 0, None
        unmarked = ExportDialog(project)
        self.assertEqual(unmarked.range_combo.count(), 1)

        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        captured = {}
        original = main_window.render_project
        try:
            main_window.render_project = lambda *args, **kwargs: captured.update(kwargs)
            window._start_job = lambda work, done, label, kind: work(None, None)
            window._export_encoder = lambda cancel: None
            snapshot = self.project()
            window._export_settings = {"range": "in-out", "fps": 60}
            window._last_export = (snapshot, self.root / "w.mp4", False)
            window._render_export()
            self.assertEqual(captured["frame_window"], (60, 120), "Frames counted at the output rate")
            self.assertEqual(captured["video_codec"], "h264")
            window._export_encoder = lambda cancel: "h264_qsv"
            window._export_settings = {"range": "all", "codec": "hevc"}
            window._last_export = (self.project(), self.root / "w.mp4", False)
            window._render_export()
            self.assertEqual((captured["video_codec"], captured["video_encoder"]), ("hevc", None),
                             "H.265 is software-only; the H.264 GPU encoder is not used")
            window._export_encoder = lambda cancel: None
            window._export_settings = {"range": "all"}
            window._last_export = (self.project(), self.root / "w.mp4", False)
            window._render_export()
            self.assertIsNone(captured["frame_window"])
        finally:
            main_window.render_project = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
