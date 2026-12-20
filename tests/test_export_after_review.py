"""Direct Final Export never exports an edit before Claude has reviewed it (decision 83, 20 Nov 2026: Claude watches
the finished edit and orders fixes; with "Direct Final Export" the export used to start right after the apply)."""
import os
import time
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from auto_edit_window import AutoEditController  # noqa: E402


class ExportAfterReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def controller(self, vidu):
        fake = types.SimpleNamespace(_vidu=lambda: vidu, REVIEW_POLL_MS=10)
        fake.export_after_review = lambda start: AutoEditController.export_after_review(fake, start)
        return fake

    def test_the_export_waits_until_the_review_is_over(self):
        state = {"reviewing": True}
        vidu = types.SimpleNamespace(reviewing=lambda: state["reviewing"])
        started = []
        self.controller(vidu).export_after_review(lambda: started.append(time.monotonic()))
        end = time.monotonic() + 0.2
        while time.monotonic() < end:
            self.app.processEvents()
        self.assertEqual(started, [], "Not while Claude reviews")
        state["reviewing"] = False
        end = time.monotonic() + 2
        while not started and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertEqual(len(started), 1)

    def test_without_a_review_it_starts_at_once(self):
        started = []
        self.controller(None).export_after_review(lambda: started.append(True))
        self.assertEqual(started, [True])


if __name__ == "__main__":
    unittest.main()
