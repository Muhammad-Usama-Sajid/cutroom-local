"""tests/_modal_guard.py: a modal dialog nobody answers fails its test with the dialog's text, never blocks the run.

unittest loads every module before it runs a test, so importing this module installs the guard for the full suite.
"""
import os
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from tests import _modal_guard

_modal_guard.install()


class _Job(QObject):
    failed = Signal(str)


class ModalGuardTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.enterContext(mock.patch.object(_modal_guard, "GRACE_S", .3))
        # Without the guard nothing would close the dialog: this closes it after 5 s so the test ends (and fails).
        safety = QTimer()
        safety.setSingleShot(True)
        safety.timeout.connect(lambda: QApplication.activeModalWidget() and QApplication.activeModalWidget().done(0))
        safety.start(5000)
        self.addCleanup(safety.stop)

    def inner(self, body):
        """Run ``body`` as a test of its own; its result."""
        class Inner(unittest.TestCase):
            def runTest(self):
                body()
        result = unittest.TestResult()
        Inner().run(result)
        return result

    def failures(self, result):
        return [text for _test, text in result.failures + result.errors]

    def test_an_unanswered_message_box_fails_its_test_with_the_text(self):
        result = self.inner(lambda: QMessageBox.warning(None, "Media job failed", "FFmpeg could not finish"))
        self.assertTrue(result.failures, "the test failed")
        self.assertTrue(all("FFmpeg could not finish" in text and "Media job failed" in text
                            for text in self.failures(result)), self.failures(result))
        self.assertEqual(_modal_guard.BLOCKED, [], "reported once, by the test that opened it")

    def test_a_message_box_opened_from_a_qt_slot_still_fails_the_test(self):
        """MainWindow._job_failed is a slot: Qt only prints an error raised there, the test must fail anyway."""
        def body():
            job = _Job()
            job.failed.connect(lambda message: QMessageBox.warning(None, "Media job failed", message))
            worker = threading.Thread(target=lambda: job.failed.emit("The range could not render"))
            worker.start()
            worker.join()
            self.app.processEvents()
        result = self.inner(body)
        self.assertEqual(len(result.failures), 1)
        self.assertIn("The range could not render", self.failures(result)[0])

    def test_an_unanswered_dialog_exec_fails_its_test(self):
        def body():
            dialog = QDialog()
            dialog.setWindowTitle("Running media job")
            dialog.exec()
        result = self.inner(body)
        self.assertTrue(result.failures)
        self.assertIn("Running media job", self.failures(result)[0])

    def test_a_dialog_the_test_answers_itself_passes(self):
        def body():
            QTimer.singleShot(50, lambda: QApplication.activeModalWidget().done(0))
            QMessageBox.question(None, "Delete recipe", "Delete it?")
        result = self.inner(body)
        self.assertEqual(self.failures(result), [])

    def test_install_twice_wraps_once(self):
        warning = vars(QMessageBox)["warning"]
        run = unittest.TestCase.run
        _modal_guard.install()
        self.assertIs(vars(QMessageBox)["warning"], warning)
        self.assertIs(unittest.TestCase.run, run)


if __name__ == "__main__":
    unittest.main()
