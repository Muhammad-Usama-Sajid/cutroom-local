"""background_jobs.Job: the ``progress`` a work function gets takes a percentage, words or both. Extensions report
words ("Searching...", "Uploading..."); the Signal(int) they were given dropped them with a PySide warning (found
by the Publish panel's implementer in the Asset Hub's and Template Studio's panels, 2026-11-07)."""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from background_jobs import Job


class JobProgressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_percent_words_and_both(self):
        def work(_cancel, progress):
            progress(25)
            progress("Searching...")
            progress(60, "Uploading...")
            progress(True)  # Not a percentage: ignored.
            return "done"
        job = Job(work)
        percents, words, results = [], [], []
        job.progress.connect(percents.append)
        job.note.connect(words.append)
        job.succeeded.connect(results.append)
        job.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not results:
            self.app.processEvents()
            time.sleep(0.01)
        job.wait(5000)
        self.app.processEvents()
        self.assertEqual(results, ["done"])
        self.assertEqual(percents, [25, 60])
        self.assertEqual(words, ["Searching...", "Uploading..."])

    def run_failing(self, error):
        def work(_cancel, _progress):
            raise error
        job = Job(work)
        failed = []
        job.failed.connect(failed.append)
        job.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not failed:
            self.app.processEvents()
            time.sleep(0.01)
        job.wait(5000)
        self.app.processEvents()
        return failed

    def test_a_refusal_is_one_info_line_and_a_bug_keeps_its_traceback(self):
        """Architecture audit (17 Nov 2026): ordinary refusals filled cutroom.log as ERRORs with full tracebacks."""
        with self.assertLogs("cutroom", "INFO") as logged:
            failed = self.run_failing(ValueError("Reverse clips at 100% speed."))
        self.assertEqual(failed, ["Reverse clips at 100% speed."])
        self.assertEqual([record.levelname for record in logged.records], ["INFO"])
        self.assertIsNone(logged.records[0].exc_info)
        with self.assertLogs("cutroom", "ERROR") as logged:
            self.run_failing(KeyError("missing"))
        self.assertIsNotNone(logged.records[0].exc_info, "a bug is logged with its traceback")


if __name__ == "__main__":
    unittest.main()
