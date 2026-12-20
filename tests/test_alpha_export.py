"""Export with transparency: ProRes 4444 .mov keeps empty areas transparent, titles opaque,
opacity as partial alpha; footage stays opaque; H.264 unchanged; dialog switches to .mov."""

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
from effects import Graphic
from export_dialog import ExportDialog
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class AlphaExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-alpha-")
        cls.root = Path(cls.directory.name)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def frame_rgba(self, path, at):
        still = self.root / f"{path.stem}-{at}.png"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-ss", str(at), "-i", str(path),
                        "-frames:v", "1", "-pix_fmt", "rgba", str(still)], check=True, capture_output=True,
                       timeout=60, **engine._process_options())
        return QImage(str(still))

    def test_title_alpha_partial_opacity_and_format(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        editor = Editor(project)
        box = editor.add_graphic(Graphic(kind="rectangle", text="", x=16, y=8, width=32, height=20, color="#ff0000"),
                                 "v1", 0, 1000, "Box")
        editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=8, height=8, color="#00ff00"),
                           "v2", 1000, 1000, "Corner")
        plain_graph = engine._build_graph(editor.project, 64, 36)[1]
        output = engine.render_project(editor.project, self.root / "title.mov", video_codec="prores4444")
        info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                          "stream=codec_name,pix_fmt,profile", "-of", "json", str(output)],
                                         check=True, capture_output=True, text=True, timeout=60,
                                         **engine._process_options()).stdout)["streams"][0]
        self.assertEqual(info["codec_name"], "prores")
        self.assertTrue(info["pix_fmt"].startswith("yuva444"), info)  # Decoder reports 4444 as yuva444p12le.
        self.assertIn("4444", info.get("profile", ""), info)
        image = self.frame_rgba(output, 0.5)
        inside, outside = image.pixelColor(32, 18), image.pixelColor(4, 30)
        self.assertEqual(inside.alpha(), 255)
        self.assertGreater(inside.red(), 240)
        self.assertEqual(outside.alpha(), 0, "Empty area stays transparent, not black")
        later = self.frame_rgba(output, 1.5)
        self.assertEqual(later.pixelColor(32, 18).alpha(), 0, "Box ended: transparent again")
        self.assertEqual(later.pixelColor(4, 4).alpha(), 255)
        transform = editor.add_effect(box, "transform")
        editor.update_effect(box, transform, {"opacity": 0.5})
        half = self.frame_rgba(engine.render_project(editor.project, self.root / "half.mov", video_codec="prores4444"), 0.5)
        self.assertLessEqual(abs(half.pixelColor(32, 18).alpha() - 128), 4, "Opacity becomes partial alpha")
        self.assertGreater(half.pixelColor(32, 18).red(), 240, "Straight colour kept")
        with self.assertRaises(engine.MediaError):
            engine.render_project(editor.project, self.root / "wrong.mp4", video_codec="prores4444")
        self.assertEqual(engine._build_graph(editor.project, 64, 36)[1].count("black@0"),
                         plain_graph.count("black@0"), "Normal graph unchanged")

    def test_footage_is_opaque_and_dialog_switches_to_mov(self):
        source = self.root / "grey.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=30:d=1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)], check=True, capture_output=True,
                       timeout=60, **engine._process_options())
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(source)]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
        image = self.frame_rgba(engine.render_project(project, self.root / "footage.mov", video_codec="prores4444"), 0.5)
        self.assertEqual({image.pixelColor(x, 18).alpha() for x in (0, 32, 63)}, {255})
        dialog = ExportDialog(project)
        dialog.file_name.setText("overlay.mp4")
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("prores4444"))
        values = dialog.settings()
        self.assertTrue(values["path"].endswith("overlay.mov"), values["path"])
        self.assertEqual(values["codec"], "prores4444")
        self.assertIn("transparent", dialog.format_label.text())
        dialog.codec_combo.setCurrentIndex(0)
        self.assertTrue(dialog.settings()["path"].endswith("overlay.mp4"))
        remembered = ExportDialog(project, initial={"codec": "prores4444"})
        self.assertEqual(remembered.settings()["codec"], "prores4444")

    def test_transparent_png_frame_and_menu(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        editor = Editor(project)
        editor.add_graphic(Graphic(kind="ellipse", text="", x=16, y=8, width=32, height=20, color="#0000ff"),
                           "v1", 0, 1000, "Badge")
        clear = QImage(str(engine.render_frame(editor.project, 500, self.root / "clear.png", transparent=True)))
        self.assertTrue(clear.hasAlphaChannel())
        self.assertEqual(clear.pixelColor(32, 18).alpha(), 255)
        self.assertGreater(clear.pixelColor(32, 18).blue(), 240)
        self.assertEqual(clear.pixelColor(2, 2).alpha(), 0, "Corner outside the badge is transparent")
        opaque = QImage(str(engine.render_frame(editor.project, 500, self.root / "opaque.png")))
        self.assertEqual(opaque.pixelColor(2, 2).getRgb(), (0, 0, 0, 255), "Default stays opaque black")
        import main_window
        from PySide6.QtWidgets import QFileDialog
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QFileDialog)["getSaveFileName"]  # As stored: put back unchanged
        try:
            window.editor = editor
            window._playhead_ms = 500
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(self.root / "menu"), ""))
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window.export_frame_png(True)
            saved = QImage(str(self.root / "menu.png"))
            self.assertEqual((saved.pixelColor(2, 2).alpha(), saved.pixelColor(32, 18).alpha()), (0, 255))
            self.assertIn("with transparency", window.statusBar().currentMessage())
        finally:
            QFileDialog.getSaveFileName = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_prores_422_hq_intermediate_is_opaque_and_matches(self):
        source = self.root / "steps.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=0x404040:s=64x36:r=30:d=1", "-vf", "drawbox=x=32:y=0:w=32:h=36:color=0xC0C0C0:t=fill",
                        "-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0", str(source)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(source)]
        project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
        output = engine.render_project(project, self.root / "master.mov", video_codec="prores422hq")
        info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                          "stream=codec_type,codec_name,pix_fmt,profile", "-of", "json", str(output)],
                                         check=True, capture_output=True, text=True, timeout=60,
                                         **engine._process_options()).stdout)["streams"]
        video = next(s for s in info if s["codec_type"] == "video")
        self.assertEqual((video["codec_name"], video["pix_fmt"]), ("prores", "yuv422p10le"))
        self.assertIn("HQ", video.get("profile", ""))
        self.assertEqual(next(s for s in info if s["codec_type"] == "audio")["codec_name"], "pcm_s16le")
        image = self.frame_rgba(output, 0.5)
        paused = QImage(str(engine.render_frame(project, 500, self.root / "paused422.png")))
        for x in (8, 48):
            got, want = image.pixelColor(x, 18), paused.pixelColor(x, 18)
            self.assertEqual(got.alpha(), 255)
            self.assertLessEqual(abs(got.green() - want.green()), 3, (x, got.getRgb(), want.getRgb()))
        dialog = ExportDialog(project)
        dialog.file_name.setText("master")
        dialog.codec_combo.setCurrentIndex(dialog.codec_combo.findData("prores422hq"))
        self.assertTrue(dialog.settings()["path"].endswith("master.mov"))
        with self.assertRaises(engine.MediaError):
            engine.render_project(project, self.root / "nope.mp4", video_codec="prores422hq")


if __name__ == "__main__":
    unittest.main()
