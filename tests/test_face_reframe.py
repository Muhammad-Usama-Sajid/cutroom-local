"""Face-driven reframe: the YuNet model is fetched on request (fake store), the detector
pipeline maps the largest face per frame to source pixels and holds through gaps (a fake
detector finds the bright square), and the Reframe dialog offers the face subject when the
model is present and runs detection as a job."""

import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import media_engine as engine
import tracking

FIXTURE_GRAPH = ("color=c=black:s=320x180:r=10:d=3[bg];color=c=white:s=40x40:r=10:d=3[sq];"
                 "[bg][sq]overlay=x='40+30*t':y='60+10*t':shortest=1,format=yuv420p")


class FakeDetector:
    """Finds the white square; reports nothing on every fourth frame to exercise the hold."""

    def __init__(self, model, size):
        self.model, self.size, self.calls = model, size, 0

    def detect(self, frame):
        import numpy as np
        self.calls += 1
        if self.calls % 4 == 0:
            return 0, None
        ys, xs = np.where(frame[:, :, 0] > 200)
        if not len(xs):
            return 0, None
        box = [float(xs.min()), float(ys.min()), float(xs.max() - xs.min() + 1), float(ys.max() - ys.min() + 1)]
        return 1, np.array([box + [0.0] * 10 + [0.9]], dtype=np.float32)


class FakeResponse(io.BytesIO):
    headers = {"Content-Length": "150000"}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class FaceReframeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_face_media_")
        cls.fixture = Path(cls.fixtures.name) / "moving.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", FIXTURE_GRAPH,
                        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(cls.fixture)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def test_download_and_detection_pipeline(self):
        with tempfile.TemporaryDirectory(prefix="cutroom_face_model_") as folder:
            self.assertIsNone(tracking.face_model_available(folder))
            progress = []
            import hashlib
            published = hashlib.sha256(b"7" * 150_000).hexdigest()  # Stands in for YuNet's pinned SHA-256.
            pin = patch.object(tracking, "FACE_MODEL_SHA256", published)
            pin.start()
            self.addCleanup(pin.stop)
            with patch("urllib.request.urlopen", return_value=FakeResponse(b"8" * 150_000)):
                with self.assertRaisesRegex(engine.MediaError, "checksum"):
                    tracking.download_face_model(folder)  # Right size, wrong file: refused and removed.
            self.assertFalse(tracking.face_model_path(folder).exists())
            self.assertEqual(list(Path(folder).rglob("*.part")), [])
            with patch("urllib.request.urlopen", return_value=FakeResponse(b"7" * 150_000)):
                path = tracking.download_face_model(folder, progress=progress.append)
            self.assertEqual(path, tracking.face_model_path(folder))
            self.assertEqual(path.stat().st_size, 150_000)
            self.assertEqual(progress[-1], 100)
            self.assertEqual(tracking.face_model_available(folder), path)
            with patch("urllib.request.urlopen", side_effect=AssertionError("already there")):
                self.assertEqual(tracking.download_face_model(folder), path)
            with patch("urllib.request.urlopen", return_value=FakeResponse(b"x" * 10)):
                with self.assertRaises(engine.MediaError):
                    tracking.download_face_model(Path(folder) / "other")
            self.assertFalse(list((Path(folder) / "other").rglob("*.part")) if (Path(folder) / "other").exists() else [])
            with patch.dict(os.environ, {"CUTROOM_FACE_MODEL": str(path)}):
                self.assertEqual(tracking.face_model_available(Path(folder) / "elsewhere"), path)
        detectors = []

        def factory(model, size):
            detectors.append(FakeDetector(model, size))
            return detectors[-1]
        track = tracking.detect_faces(self.fixture, in_ms=0, duration_ms=3000, fps=10, model="fake.onnx",
                                      detector_factory=factory)
        self.assertEqual(len(track), 30)
        self.assertEqual(detectors[0].size, (320, 180), "No downscale below the working width")
        x, y, w, h = track[0]
        self.assertLessEqual(abs(x - 40), 2)
        self.assertLessEqual(abs(y - 60), 2)
        self.assertLessEqual(abs(w - 40), 3)
        self.assertEqual(track[3], track[2], "A frame without a face holds the last one")
        self.assertLessEqual(abs(track[20][0] - (40 + 30 * 2.0)), 3, track[20])
        with self.assertRaises(engine.MediaError):
            tracking.detect_faces(self.fixture, in_ms=0, duration_ms=1000, fps=10, model="missing.onnx")

    def test_dialog_uses_the_face_model_as_a_job(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom_face_ui_") as folder:
            root = Path(folder)
            media = root / "moving.mp4"
            shutil.copyfile(self.fixture, media)
            model = root / "yunet.onnx"
            model.write_bytes(b"0" * 150_000)
            window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
            window._error = Mock()
            window.show()
            self.app.processEvents()
            modal = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
            modal.start()
            try:
                window.editor.set_sequence_settings(width=320, height=180, fps=10)
                window.editor.mark_saved()
                window._refresh()
                window.import_files([media])
                self.wait_idle(window)
                source_id = window.editor.project.sources[0].id
                clip_id = window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
                window.editor.reset(window.editor.project)
                window._refresh()
                window.timeline.set_selected(clip_id)
                window._seek_timeline(0)
                # Without a model: the face choice is disabled and a download button is offered.
                with patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Rejected):
                    window.reframe_dialog()
                self.assertFalse(window._reframe_subject.model().item(1).isEnabled())
                self.assertEqual(window._reframe_subject.currentData(), "mask")
                # With the model (env override) and no mask, the face is the default subject and detection runs as a job.
                seen = {}

                def fake_detect(path, **options):
                    seen.update(options)
                    return [(40 + 3 * n, 60 + n, 40, 40) for n in range(30)]
                with patch.dict(os.environ, {"CUTROOM_FACE_MODEL": str(model)}), \
                        patch.object(tracking, "detect_faces", side_effect=fake_detect), \
                        patch.object(QDialog, "exec", new=lambda dialog: QDialog.DialogCode.Accepted):
                    window.reframe_dialog()
                    self.assertEqual(window._reframe_subject.currentData(), "face")
                    self.assertIsNotNone(window.job)
                    self.wait_idle(window)
                self.assertEqual(seen["model"], model)
                self.assertEqual((seen["in_ms"], seen["duration_ms"]), (0, 3000))
                project = window.editor.project
                self.assertEqual((project.width, project.height), (1080, 1920))
                transform = project.clip(clip_id).effects[0]
                self.assertEqual(transform.kind, "transform")
                self.assertGreater(transform.keyframes["x"][0].value, transform.keyframes["x"][-1].value)
                window._error.assert_not_called()
            finally:
                modal.stop()
                window.live_playback.stop()
                window.live_preview.stop()
                if window.job:
                    window.job.cancel()
                    self.wait_idle(window)
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def wait_idle(self, window):
        deadline = time.monotonic() + 60
        while window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(window.job)


if __name__ == "__main__":
    unittest.main()
