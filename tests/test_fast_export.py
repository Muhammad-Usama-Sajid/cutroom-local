"""Fast export by default, exact as Reference quality (owner's request 77; SPEED_REPORT.md).

The export graph uses the live-playback stand-ins unless the owner ticks Reference quality; the engine itself keeps
the exact path as its default, so every exactness test elsewhere is unchanged. Checked here: the fast export stays
within the tolerances the stand-ins' own tests hold (colour at most 2 of 255; scaled / rotated pictures resampled
smoothly: mean at most 4 of 255 and few clearly different pixels); a windowed fast render works (the time switch is
not added to stand-ins); stills are fitted once and then cloned; the dialog and the window pass the choice on."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import media_engine as engine
from effects import Graphic
from project import Editor, Project


def frames(path: Path, count: int, width: int, height: int):
    """The file's own samples (Y, Cb, Cr planes of yuv420p), one row per frame: an export stores YUV, and going back
    to RGB would multiply a 2-level difference by the colour matrix (up to about 4 in RGB)."""
    ffmpeg, _ffprobe = engine.discover_tools()
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-frames:v", str(count), "-f", "rawvideo",
                          "-pix_fmt", "yuv420p", "-"], capture_output=True, check=True, timeout=300).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, width * height * 3 // 2).astype(np.int16)


class FastExportTests(unittest.TestCase):
    WIDTH, HEIGHT = 320, 180

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-fast-export-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "pattern.mp4"
        ffmpeg, _ffprobe = engine.discover_tools()
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=s={cls.WIDTH}x{cls.HEIGHT}:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast",
                        "-qp", "0", "-pix_fmt", "yuv444p", str(cls.source)], check=True, capture_output=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def project(self, **effects):
        editor = Editor(Project.new("Fast export"))
        editor.set_sequence_settings(width=self.WIDTH, height=self.HEIGHT, fps=30)
        clip = editor.add_clip(editor.add_source(engine.probe_media(self.source)), "v1", 0, 0, 2000)
        for kind, params in effects.items():
            editor.update_effect(clip, editor.add_effect(clip, kind), params)
        return editor

    def both(self, project, name, window=None):
        reference = engine.render_project(project, self.root / f"{name}-reference.nut", overwrite=True,
                                          intermediate=True, frame_window=window)
        fast = engine.render_project(project, self.root / f"{name}-fast.nut", overwrite=True, intermediate=True,
                                     frame_window=window, fast=True)
        count = (window[1] - window[0]) if window else 60
        return frames(reference, count, self.WIDTH, self.HEIGHT), frames(fast, count, self.WIDTH, self.HEIGHT)

    def test_colour_exports_within_two_levels_of_the_reference(self):
        editor = self.project(color={"exposure": 0.2, "saturation": 1.3, "contrast": 1.1})
        reference, fast = self.both(editor.project, "colour")
        difference = np.abs(reference - fast)
        self.assertEqual(reference.shape, fast.shape)
        self.assertLessEqual(int(difference.max()), 2, "Colour: the stand-in's tested tolerance")
        self.assertLessEqual(float(difference.mean()), 0.6)

    def test_scaled_and_rotated_pictures_within_the_stand_in_tolerance(self):
        editor = self.project(transform={"scale": 1.1, "rotation": 2.0})
        reference, fast = self.both(editor.project, "transform")
        difference = np.abs(reference - fast)
        self.assertLessEqual(float(difference.mean()), 4.0, "Bilinear against nearest-pixel resampling")
        self.assertLessEqual(float((difference > 24).mean()), 0.05)

    def test_a_windowed_fast_render_works_and_matches_the_full_one(self):
        """Export windows used to add a time switch (enable) to every effect filter; the stand-ins' format and scale
        filters refuse it, so a windowed fast render failed (found by the speed investigation)."""
        editor = self.project(color={"saturation": 1.5}, transform={"scale": 1.2})
        reference, fast = self.both(editor.project, "window", window=(10, 20))
        self.assertEqual(fast.shape[0], 10)
        self.assertLessEqual(float(np.abs(reference - fast).mean()), 4.0)

    def test_stills_are_fitted_once_then_cloned(self):
        editor = self.project()
        editor.add_graphic(Graphic(kind="text", text="Caption", x=10, y=120, width=300, height=50, font_size=24,
                                   color="#ffffff"), "v2", 0, 2000)
        _arguments, graph = engine._build_graph(editor.project, self.WIDTH, self.HEIGHT)
        still = next(part for part in graph.split(";") if "select=eq(n" in part and "tpad=" in part)
        self.assertLess(still.index("scale="), still.index("tpad="), "Fit the one picture, then clone it")

    def test_the_dialog_defaults_to_fast_and_the_window_passes_the_choice_on(self):
        import main_window
        from export_dialog import ExportDialog
        editor = self.project(color={"saturation": 1.2})
        dialog = ExportDialog(editor.project, initial={"folder": str(self.root), "filename": "out.mp4"})
        self.assertFalse(dialog.reference_box.isChecked(), "Fast by default (owner's request 77)")
        self.assertFalse(dialog.settings()["reference"])
        dialog.reference_box.setChecked(True)
        self.assertTrue(dialog.settings()["reference"])
        sound = dialog.codec_combo.findData("mp3")
        dialog.codec_combo.setCurrentIndex(sound)
        self.assertFalse(dialog.reference_box.isEnabled(), "Not used for a sound-only file")
        dialog.deleteLater()
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original, captured = main_window.render_project, {}
        try:
            main_window.render_project = lambda *args, **kwargs: captured.update(kwargs)
            window._start_job = lambda work, done, label, kind: work(None, None)
            window._export_encoder = lambda cancel: None
            for reference, expected in ((False, True), (True, False)):
                window._export_settings = {"range": "all", "codec": "h264", "reference": reference}
                window._last_export = (editor.project, self.root / f"w{reference}.mp4", False)
                window._render_export()
                self.assertEqual(captured["fast"], expected, reference)
            window._export_settings = {"range": "all", "codec": "h264"}  # Older saved settings: fast.
            window._render_export()
            self.assertTrue(captured["fast"])
        finally:
            main_window.render_project = original
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
