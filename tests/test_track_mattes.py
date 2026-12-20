"""Track mattes: the video track above becomes the alpha/luma (or inverted) matte of the track
below; the matte itself is never shown; robust to splits; paused = export; undo/reopen;
pen-path mattes; tolerant when no track is above."""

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
from project import Clip, Editor, Project, Track


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class TrackMatteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-matte-")
        cls.root = Path(cls.directory.name)
        run = lambda *a: subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *a], check=True,
                                        capture_output=True, timeout=60, **engine._process_options())
        lossless = ("-c:v", "libx264", "-pix_fmt", "yuv444p", "-qp", "0")
        run("-f", "lavfi", "-i", "color=c=blue:s=64x36:r=30:d=2", *lossless, str(cls.root / "plate.mp4"))
        run("-f", "lavfi", "-i", "color=c=red:s=64x36:r=30:d=2", *lossless, str(cls.root / "fill.mp4"))
        # Luma ramp: left half black, right half white.
        run("-f", "lavfi", "-i", "color=c=black:s=64x36:r=30:d=2", "-vf",
            "drawbox=x=32:y=0:w=32:h=36:color=white:t=fill", *lossless, str(cls.root / "luma.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        """V1 blue plate, V2 red fill (target), V3 matte track above it."""
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / n) for n in ("plate.mp4", "fill.mp4", "luma.mp4")]
        project.tracks.insert(2, Track("v3", "V3", "Video"))
        project.clips = [Clip("plate", project.sources[0].id, "v1", 0, 0, 2000),
                         Clip("fill", project.sources[1].id, "v2", 0, 0, 2000)]
        return Editor(project)

    def rgb(self, project, x, y, at=1000):
        image = QImage(str(engine.render_frame(project, at, self.root / f"m{os.urandom(4).hex()}.png")))
        return image.pixelColor(x, y).getRgb()[:3]

    def assertColor(self, got, want, tolerance=6):
        self.assertLessEqual(max(abs(a - b) for a, b in zip(got, want)), tolerance, (got, want))

    def test_alpha_matte_from_a_shape_and_inverted_and_export(self):
        editor = self.editor()
        plain = engine._build_graph(editor.project, 64, 36)
        editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=32, height=36, color="#00ff00"),
                           "v3", 500, 1000, "Matte box")
        self.assertColor(self.rgb(editor.project, 8, 18), (0, 255, 0), 2)  # Before: the green box is just a layer.
        editor.set_track_matte("v2", "alpha")
        self.assertColor(self.rgb(editor.project, 8, 18), (255, 0, 0))   # Inside the box: red fill shows.
        self.assertColor(self.rgb(editor.project, 48, 18), (0, 0, 255))  # Outside: the plate below.
        self.assertColor(self.rgb(editor.project, 8, 18, 250), (0, 0, 255), 6)  # No matte clip yet: fill hidden.
        editor.set_track_matte("v2", "alpha_inverted")
        self.assertColor(self.rgb(editor.project, 8, 18), (0, 0, 255))
        self.assertColor(self.rgb(editor.project, 48, 18), (255, 0, 0))
        self.assertColor(self.rgb(editor.project, 8, 18, 250), (255, 0, 0), 6)  # Inverted, empty matte: all shown.
        output = engine.render_project(editor.project, self.root / "matte.mp4", quality="High")
        for at, x, want in (("1.0", 8, (0, 0, 255)), ("1.0", 48, (255, 0, 0)), ("0.25", 8, (255, 0, 0))):
            still = self.root / f"matte-{at}-{x}.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-ss", at, "-i", str(output), "-frames:v", "1",
                            str(still)], check=True, capture_output=True, timeout=60, **engine._process_options())
            self.assertColor(QImage(str(still)).pixelColor(x, 18).getRgb()[:3], want, 12)
        editor.undo()
        editor.undo()
        editor.undo()
        self.assertEqual(engine._build_graph(editor.project, 64, 36), plain, "Undo restores the exact graph")

    def test_luma_matte_split_safe_reopen_and_pen_path(self):
        editor = self.editor()
        editor.project.clips.append(Clip("luma", editor.project.sources[2].id, "v3", 0, 0, 2000))
        editor.set_track_matte("v2", "luma")
        self.assertColor(self.rgb(editor.project, 8, 18), (0, 0, 255))   # Black luma: transparent.
        self.assertColor(self.rgb(editor.project, 48, 18), (255, 0, 0))  # White luma: opaque.
        editor.split_clip("luma", 1000)
        editor.split_clip("fill", 700)
        self.assertColor(self.rgb(editor.project, 48, 18, 1500), (255, 0, 0), 6)
        self.assertColor(self.rgb(editor.project, 8, 18, 1500), (0, 0, 255), 6)
        editor.set_track_matte("v2", "luma_inverted")
        self.assertColor(self.rgb(editor.project, 8, 18), (255, 0, 0))
        reopened = Project.from_dict(editor.project.to_dict())
        reopened.validate()
        self.assertEqual(reopened.track("v2").matte_mode, "luma_inverted")
        with self.assertRaises(ValueError):
            editor.set_track_matte("v2", "chroma")
        with self.assertRaises(ValueError):
            editor.set_track_matte("a1", "alpha")
        # Pen-drawn path as an alpha matte = a pen mask on the footage below.
        pen = self.editor()
        triangle = [[0, 0, 0, 0, 0, 0], [1, 0, 1, 0, 1, 0], [0, 1, 0, 1, 0, 1]]
        pen.add_graphic(Graphic(kind="path", text="", x=0, y=0, width=64, height=36, color="#ffffff",
                                path_points=triangle), "v3", 0, 2000, "Pen matte")
        pen.set_track_matte("v2", "alpha")
        self.assertColor(self.rgb(pen.project, 4, 4), (255, 0, 0))    # Inside the triangle.
        self.assertColor(self.rgb(pen.project, 60, 32), (0, 0, 255))  # Outside it.

    def test_matte_with_groups_elsewhere_and_window_dialog(self):
        editor = self.editor()
        editor.project.tracks.insert(0, Track("v0", "V0", "Video"))
        # A visual group elsewhere (its track composites on top: keep it to a small corner box).
        corner = editor.add_graphic(Graphic(kind="rectangle", text="", x=56, y=28, width=8, height=8,
                                            color="#ffffff"), "v0", 0, 2000, "Corner")
        editor.create_layer_group("Corner group", [corner])
        self.assertColor(self.rgb(editor.project, 60, 32), (255, 255, 255), 2)
        editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=32, height=36, color="#00ff00"),
                           "v3", 0, 2000, "Matte box")
        editor.set_track_matte("v2", "alpha")
        self.assertColor(self.rgb(editor.project, 8, 18), (255, 0, 0))
        self.assertColor(self.rgb(editor.project, 48, 18), (0, 0, 255))
        with self.assertRaises(ValueError):
            editor.set_track_matte("v0", "alpha")  # Grouped layers: not in this version.
        import main_window
        from PySide6.QtWidgets import QInputDialog
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QInputDialog)["getItem"]  # As stored: put back unchanged
        try:
            window.editor.project = self.editor().project
            window.timeline.set_project(window.editor.project) if hasattr(window.timeline, "set_project") else None
            window._selected_clip = lambda: window.editor.project.clip("fill")
            QInputDialog.getItem = staticmethod(lambda *a, **k: ("Luma inverted", True))
            window.track_matte_dialog()
            self.assertEqual(window.editor.project.track("v2").matte_mode, "luma_inverted")
            self.assertTrue(any(a.text() == "Track Matte..." for a in window.findChildren(main_window.QAction)))
        finally:
            QInputDialog.getItem = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_no_track_above_means_no_matte_and_audio_untouched(self):
        editor = self.editor()
        editor.set_track_matte("v3", "alpha")  # No video track above V3.
        self.assertColor(self.rgb(editor.project, 8, 18), (255, 0, 0), 2)
        graph = engine._build_graph(editor.project, 64, 36)[1]
        self.assertNotIn("c3_mode=multiply", graph)
        editor.set_track_matte("v3", "")
        editor.set_track_matte("v1", "alpha")  # Track above (V2, opaque red) becomes the plate's matte.
        self.assertColor(self.rgb(editor.project, 8, 18), (0, 0, 255), 6)  # Opaque matte keeps the plate; red never shown.
        editor.set_track_matte("v1", "alpha_inverted")
        self.assertColor(self.rgb(editor.project, 8, 18), (0, 0, 0), 6)  # Inverted opaque matte: nothing but black base.


if __name__ == "__main__":
    unittest.main()
