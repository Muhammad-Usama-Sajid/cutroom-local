"""Selectable slow-motion interpolation: frame sampling (as before), frame blending and
optical flow (minterpolate) for Clip Speed below 100 % and for smooth speed ramps. The
frames in between really lie between the source frames (a moving square lands halfway);
paused frames equal the export; live playback keeps sampling; the dialog sets it."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import SCHEMA_VERSION, SPEED_INTERPOLATIONS, Clip, Editor, Project

# A 40 px white square moving 100 px per second (10 px per source frame at 10 fps) over black.
FIXTURE_GRAPH = ("color=c=black:s=320x180:r=10:d=3[bg];color=c=white:s=40x40:r=10:d=3[sq];"
                 "[bg][sq]overlay=x='40+100*t':y=60:shortest=1,format=yuv420p")


def left_edge(path, y=80, threshold=128):
    """First column brighter than the threshold on row y (the square's left edge), or None."""
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    for x in range(image.width()):
        if (image.pixel(x, y) >> 16) & 255 > threshold:
            return x
    return None


def brightness(path, x, y=80):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    return (image.pixel(x, y) >> 16) & 255


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class SpeedInterpolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-slowmo-")
        cls.root = Path(cls.directory.name)
        cls.source = cls.root / "square.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", FIXTURE_GRAPH,
                        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(cls.source)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def project(self, speed, interpolation):
        project = Project.new()
        project.width, project.height, project.fps = 320, 180, 10
        editor = Editor(project)
        source_id = editor.add_source(engine.probe_media(self.source))
        clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        editor.set_clip_speed(clip_id, speed, interpolation)
        return editor.project, clip_id

    def test_schema_validation_and_graphs(self):
        self.assertGreaterEqual(SCHEMA_VERSION, 9, "Schema 9 introduced speed_interpolation")
        self.assertEqual(SPEED_INTERPOLATIONS, ("sampling", "blend", "flow"))
        project, clip_id = self.project(0.5, "flow")
        clip = project.clip(clip_id)
        self.assertEqual((clip.speed, clip.speed_interpolation, clip.duration_ms), (0.5, "flow", 4000))
        reloaded = Project.from_dict(project.to_dict())
        self.assertEqual(reloaded.clip(clip_id).speed_interpolation, "flow")
        old = project.to_dict()
        old["schema_version"] = 8
        for record in old["clips"]:
            record.pop("speed_interpolation")
        self.assertEqual(Project.from_dict(old).clip(clip_id).speed_interpolation, "sampling", "Older projects sample")
        with self.assertRaises(ValueError):
            Editor(project).set_clip_speed(clip_id, 0.5, "cubic")
        bad = Project.from_dict(project.to_dict())
        bad.clip(clip_id).speed_interpolation = "nearest"
        with self.assertRaises(ValueError):
            bad.validate()
        _inputs, graph = engine._build_graph(project, 320, 180)
        self.assertIn("setpts=PTS/0.5,minterpolate=fps=10:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,", graph)
        with engine.fast_effects():
            _inputs, live = engine._build_graph(project, 320, 180)
        self.assertNotIn("minterpolate", live, "Live playback keeps sampling")
        blended, blended_id = self.project(0.5, "blend")
        # Blend is FFmpeg's framerate filter since the time-stretch engines (time_stretch.py): the two neighbours
        # weighted by their distance in time, cheap enough for live playback.
        self.assertIn("setpts=PTS/0.5,framerate=fps=10,", engine._build_graph(blended, 320, 180)[1])
        sampled, _ = self.project(0.5, "sampling")
        self.assertNotIn("minterpolate", engine._build_graph(sampled, 320, 180)[1])
        fast, _ = self.project(2.0, "flow")
        self.assertNotIn("minterpolate", engine._build_graph(fast, 320, 180)[1], "Fast motion drops frames")
        self.assertIn("setpts=PTS/2.0,", engine._build_graph(fast, 320, 180)[1])

    def test_slow_motion_frames_lie_between_the_source_frames(self):
        # Timeline frame 1 (100 ms) at half speed shows source time 50 ms: a square from
        # x = 40 (frame 0) and x = 50 (frame 1) should land near x = 45 with optical flow.
        edges = {}
        for interpolation in ("flow", "blend", "sampling"):
            project, _clip_id = self.project(0.5, interpolation)
            movie = self.root / f"{interpolation}.nut"
            engine.render_project(project, movie, intermediate=True)
            frame = self.root / f"{interpolation}-1.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(movie), "-vf", "select=eq(n\\,1)",
                            "-frames:v", "1", str(frame)], check=True, capture_output=True, timeout=60,
                           **engine._process_options())
            edges[interpolation] = left_edge(frame)
            paused = engine.render_frame(project, 100, self.root / f"{interpolation}-paused.png", overwrite=True)
            if interpolation == "flow":
                self.assertLessEqual(abs(left_edge(paused) - edges["flow"]), 1, "Paused frame = export frame")
                self.assertLessEqual(abs(brightness(paused, 60) - brightness(frame, 60)), 24)
        self.assertLessEqual(abs(edges["flow"] - 45), 2, edges)
        self.assertIn(edges["sampling"], (40, 50), edges)
        blend = self.root / "blend-1.png"
        self.assertTrue(60 <= brightness(blend, 45) <= 190, "Only one neighbour covers x = 45: a half blend")
        self.assertGreater(brightness(blend, 60), 230, "Both neighbours cover x = 60")
        # Frame 0 and frame 2 are the untouched source frames whatever the mode.
        for interpolation in ("flow", "blend", "sampling"):
            frame = self.root / f"{interpolation}-2.png"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", str(self.root / f"{interpolation}.nut"),
                            "-vf", "select=eq(n\\,2)", "-frames:v", "1", str(frame)], check=True, capture_output=True,
                           timeout=60, **engine._process_options())
            self.assertLessEqual(abs(left_edge(frame) - 50), 1, (interpolation, left_edge(frame)))

    def test_smooth_ramp_can_interpolate(self):
        from speed_curve import speed_curve_media
        project, clip_id = self.project(1.0, "sampling")
        with self.assertRaises(ValueError):
            speed_curve_media(project, clip_id, self.root / "ramp", start_speed=1.0, end_speed=0.5, keep_sound=False,
                              interpolation="nearest")
        path, length = speed_curve_media(project, clip_id, self.root / "ramp", start_speed=1.0, end_speed=0.5,
                                         keep_sound=False, interpolation="flow")
        self.assertTrue(path.is_file())
        self.assertGreater(length, 2000)
        probe = engine.probe_media(path)
        self.assertEqual(probe.width, 320)

    def test_dialog_sets_speed_and_interpolation(self):
        app = QApplication.instance() or QApplication([])
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "app", offer_recovery=False)
        original_exec = QDialog.exec
        try:
            project, clip_id = self.project(1.0, "sampling")
            window.editor = Editor(project)
            window._selected_clip = lambda: window.editor.project.clip(clip_id)

            def accept(dialog):
                _dialog, spin, combo = window._speed_dialog
                spin.setValue(50)
                combo.setCurrentIndex(combo.findData("flow"))
                return QDialog.DialogCode.Accepted
            QDialog.exec = accept
            window.set_selected_speed()
            clip = window.editor.project.clip(clip_id)
            self.assertEqual((clip.speed, clip.speed_interpolation, clip.duration_ms), (0.5, "flow", 4000))
            self.assertIn("optical flow", window.statusBar().currentMessage())
            # The smooth ramp dialog carries the same choice to the renderer.
            seen = {}
            import speed_curve

            def fake_ramp(*args, **kwargs):
                seen.update(kwargs)
                raise ValueError("stop here")
            window._start_job = lambda work, done, label, kind: self._run_quietly(work)
            window.editor.set_clip_speed(clip_id, 1.0, "sampling")

            def accept_ramp(dialog):
                window._smooth_ramp_interpolation.setCurrentIndex(window._smooth_ramp_interpolation.findData("blend"))
                return QDialog.DialogCode.Accepted
            QDialog.exec = accept_ramp
            original = speed_curve.speed_curve_media
            speed_curve.speed_curve_media = fake_ramp
            try:
                window.smooth_ramp_dialog()
            finally:
                speed_curve.speed_curve_media = original
            self.assertEqual(seen.get("interpolation"), "blend")
        finally:
            QDialog.exec = original_exec
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            app.processEvents()

    @staticmethod
    def _run_quietly(work):
        try:
            work(threading.Event(), lambda value: None)
        except ValueError:
            pass


if __name__ == "__main__":
    unittest.main()
