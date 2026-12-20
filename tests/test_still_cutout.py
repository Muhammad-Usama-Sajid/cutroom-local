"""Still cut-outs (plan v2 B6, section 6.5 row 11): subject_isolation.cut_out_still makes a transparent PNG of a
picture's subject once - the person model's mask when there is a person, otherwise (no person, no model, or a
click) the object path (GrabCut from a box or a click) - and asking again returns the same file without work."""

from pathlib import Path
import tempfile
import unittest

import media_engine as engine
import subject_isolation


def picture(path, *, disc=(320, 240), radius=110):
    """A 640 x 480 picture: a red disc on a light grey, slightly textured background."""
    import cv2
    import numpy as np
    generator = np.random.default_rng(5)
    frame = np.clip(200 + generator.normal(0, 4, (480, 640, 3)), 0, 255).astype(np.uint8)
    cv2.circle(frame, disc, radius, (40, 40, 220), -1)
    cv2.imwrite(str(path), frame)
    return path


class Person:
    """A stand-in person model: everything left of x = 300 is the person."""
    def __init__(self, *_args):
        pass

    def mask(self, frame):
        import numpy as np
        probability = np.zeros(frame.shape[:2], dtype=np.float32)
        probability[:, :300] = 1.0
        return probability


class Nobody(Person):
    def mask(self, frame):
        import numpy as np
        return np.zeros(frame.shape[:2], dtype=np.float32)


@unittest.skipUnless(subject_isolation.available(), "OpenCV needed")
class StillCutoutTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="cutroom-still-cutout-")
        self.root = Path(self.directory.name)
        self.photo = picture(self.root / "photo.png")
        self.out = self.root / "cutouts"
        self.no_model = self.root / "no-model.tflite"   # Never this PC's model folder.

    def tearDown(self):
        self.directory.cleanup()

    def alpha(self, path):
        import cv2
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        self.assertEqual(image.shape[2], 4, "A transparent PNG")
        return image[:, :, 3]

    def test_without_a_person_the_object_is_cut_out(self):
        result = subject_isolation.cut_out_still(self.photo, self.out, model=self.no_model)
        self.assertEqual(result["method"], "object")
        self.assertFalse(result["cached"])
        alpha = self.alpha(result["path"])
        self.assertGreater(int(alpha[240, 320]), 200, "The disc stays")
        self.assertLess(int(alpha[20, 20]), 30, "The background goes")
        self.assertLess(int(alpha[240, 560]), 30)
        nobody = subject_isolation.cut_out_still(self.photo, self.root / "other", segmenter_factory=Nobody)
        self.assertEqual(nobody["method"], "object", "A picture without a person is not refused")

    def test_a_person_uses_the_person_mask(self):
        result = subject_isolation.cut_out_still(self.photo, self.out, segmenter_factory=Person)
        self.assertEqual(result["method"], "person")
        alpha = self.alpha(result["path"])
        self.assertGreater(int(alpha[240, 100]), 200)
        self.assertLess(int(alpha[240, 500]), 30)
        again = subject_isolation.cut_out_still(self.photo, self.out, segmenter_factory=Person)
        self.assertTrue(again["cached"])
        self.assertEqual(again["method"], "person")

    def test_made_once_and_a_click_picks_the_object(self):
        first = subject_isolation.cut_out_still(self.photo, self.out, model=self.no_model)
        stamp = first["path"].stat().st_mtime_ns
        again = subject_isolation.cut_out_still(self.photo, self.out, model=self.no_model)
        self.assertTrue(again["cached"])
        self.assertEqual(again["path"], first["path"])
        self.assertEqual(again["path"].stat().st_mtime_ns, stamp, "Nothing was made again")
        clicked = subject_isolation.cut_out_still(self.photo, self.out, point=(0.5, 0.5))
        self.assertNotEqual(clicked["path"], first["path"], "Another choice is another file")
        self.assertEqual(clicked["method"], "object")
        self.assertGreater(int(self.alpha(clicked["path"])[240, 320]), 200)
        picture(self.photo, disc=(200, 200), radius=80)   # A changed picture is cut out again.
        changed = subject_isolation.cut_out_still(self.photo, self.out, model=self.no_model)
        self.assertFalse(changed["cached"])

    def test_missing_or_unreadable_pictures_say_so(self):
        with self.assertRaises(engine.MediaError):
            subject_isolation.cut_out_still(self.root / "missing.png", self.out)
        broken = self.root / "broken.png"
        broken.write_bytes(b"not a picture")
        with self.assertRaises(engine.MediaError):
            subject_isolation.cut_out_still(broken, self.out)


@unittest.skipUnless(subject_isolation.available(), "OpenCV needed")
class CutOutMenuTests(unittest.TestCase):
    def test_the_menu_action_adds_the_cut_out_to_the_media_bin(self):
        import os
        import time
        from unittest.mock import Mock, patch
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QMessageBox
        from main_window import MainWindow
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom_still_cutout_ui_") as folder:
            root = Path(folder)
            photo = picture(root / "photo.png")
            window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
            window._error = Mock()

            def wait_idle():
                deadline = time.monotonic() + 120
                while window.job and time.monotonic() < deadline:
                    app.processEvents()
                    QTest.qWait(10)
                app.processEvents()
            try:
                with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok):
                    window.import_files([photo])
                    wait_idle()
                    source_id = window.editor.project.sources[0].id
                    clip_id = window.editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
                    window._refresh()
                    window.timeline.set_selected(clip_id)
                    window.cut_out_picture_subject()
                    self.assertIsNotNone(window.job, "It runs as a job")
                    wait_idle()
                    deadline = time.monotonic() + 30
                    while len(window.editor.project.sources) < 2 and time.monotonic() < deadline:
                        QTest.qWait(20)
                    wait_idle()
                    names = [source.name for source in window.editor.project.sources]
                    self.assertEqual(len(names), 2, names)
                    self.assertIn("cutout", names[1])
                    self.assertTrue(str(window.editor.project.sources[1].path).startswith(str(root / "appdata")))
                    window._error.assert_not_called()
            finally:
                if window.job:
                    window.job.cancel()
                    wait_idle()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
