"""Render queue: sequential exports, failures do not stop the queue."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
from project import Clip, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class RenderQueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_queue_renders_in_order_and_continues_after_a_failure(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom-queue-") as directory:
            root = Path(directory)
            media = root / "clip.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x36:r=30:d=1",
                            "-f", "lavfi", "-i", "sine=duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                            "-shortest", str(media)], check=True, capture_output=True, timeout=60, **engine._process_options())
            window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
            errors = []
            window._error = lambda *a: errors.append(a)
            try:
                project = Project.new("Queue")
                project.width, project.height, project.fps = 64, 36, 30
                project.sources = [engine.probe_media(media)]
                project.clips = [Clip("c", project.sources[0].id, "v1", 0, 0, 1000)]
                existing = root / "exists.mp4"
                existing.write_bytes(b"keep me")
                values = lambda name: {"path": str(root / name), "quality": "Small File", "width": 64, "height": 36,
                                       "fps": 30, "overwrite": False}
                window.enqueue_export(project, values("one.mp4"))
                window.enqueue_export(project, values("exists.mp4"))    # Will fail: no overwrite.
                window.enqueue_export(project, values("two.mp4"))
                with self.assertRaisesRegex(ValueError, "already in the queue"):
                    window.enqueue_export(project, values("two.mp4"))
                window.start_render_queue()
                deadline = time.monotonic() + 120
                while (window._queue_running or window.job) and time.monotonic() < deadline:
                    self.app.processEvents()
                    time.sleep(.005)
                statuses = [item["status"] for item in window.render_queue]
                self.assertEqual(statuses, ["done", "failed", "done"], [i["message"] for i in window.render_queue])
                self.assertTrue((root / "one.mp4").is_file() and (root / "two.mp4").is_file())
                self.assertEqual(existing.read_bytes(), b"keep me", "A failed item never damages an existing file")
                self.assertEqual(errors, [], "Queue failures are reported in the queue, not as blocking dialogs")
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


class QueueControlTests(unittest.TestCase):
    """The queue's controls with a stand-in export (no FFmpeg): pause, resume, cancel, reorder, retry, restart,
    keeping Windows awake and the status bar words (decisions P16 and Q21)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        import threading
        from unittest.mock import patch
        import job_queue
        self._folder = tempfile.TemporaryDirectory(prefix="cutroom-queue-controls-")
        self.root = Path(self._folder.name)
        self.gates: dict[str, threading.Event] = {}  # An output's name -> released when that export may finish.
        self.fail_names: set[str] = set()
        self.ran: list[str] = []
        self.awake_calls: list[int] = []
        self.patches = [patch("main_window.export_work", side_effect=self.fake_export_work),
                        patch.object(job_queue, "set_thread_execution_state",
                                     side_effect=lambda flags: self.awake_calls.append(flags) or 1)]
        for active in self.patches:
            active.start()
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            for gate in self.gates.values():
                gate.set()
            self.wait(lambda: not window.job, window)
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
        self.app.processEvents()
        for active in self.patches:
            active.stop()
        self._folder.cleanup()

    def fake_export_work(self, snapshot, destination, settings, **_options):
        from media_engine import RenderCancelled
        name = Path(destination).name

        def work(cancel, progress):
            self.ran.append(name)
            progress(40)
            gate = self.gates.get(name)
            while gate is not None and not gate.wait(.01):
                if cancel.is_set():
                    raise RenderCancelled("Cancelled.")
            if name in self.fail_names:
                raise RuntimeError(f"{name} could not be written")
            return destination
        return work, False

    def window(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        window._error = lambda *a: self.fail(f"A blocking dialog: {a}")
        self.windows.append(window)
        return window

    def wait(self, condition, window, seconds=20):
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        return condition()

    def add(self, window, *names):
        project = Project.new("Queue")
        return [window.enqueue_export(project, {"path": str(self.root / name), "quality": "Small File",
                                                "overwrite": False}) for name in names]

    def statuses(self, window):
        return [item["status"] for item in window.render_queue]

    def test_pause_finishes_the_running_item_then_waits_and_resume_goes_on(self):
        import threading
        from job_queue import ES_CONTINUOUS, ES_SYSTEM_REQUIRED
        window = self.window()
        self.gates["one.mp4"] = threading.Event()
        self.add(window, "one.mp4", "two.mp4", "three.mp4")
        window.start_render_queue()
        self.assertTrue(self.wait(lambda: window._queue_label is not None
                                  and window._queue_label.text() == "Queue: 1 of 3, 40 %", window),
                        window._queue_label and window._queue_label.text())
        self.assertTrue(window._queue_label.isVisibleTo(window))
        self.assertEqual(self.awake_calls, [ES_CONTINUOUS | ES_SYSTEM_REQUIRED], "Windows is kept awake")
        window.pause_render_queue()
        self.assertEqual(self.statuses(window), ["running", "paused", "paused"])
        self.assertIn("pauses after this one", window._queue_label.text())
        self.gates["one.mp4"].set()
        self.assertTrue(self.wait(lambda: not window.job and self.statuses(window)[0] == "done", window))
        self.app.processEvents()
        self.assertEqual(self.statuses(window), ["done", "paused", "paused"], "Nothing more runs while paused")
        self.assertEqual(self.awake_calls[-1], ES_CONTINUOUS, "Paused: Windows may sleep again")
        self.assertFalse(window._queue_label.isVisibleTo(window))
        window.start_render_queue()  # Resume.
        self.assertTrue(self.wait(lambda: not window._queue_running and not window.job, window))
        self.assertEqual(self.statuses(window), ["done", "done", "done"])
        self.assertEqual(self.ran, ["one.mp4", "two.mp4", "three.mp4"])
        self.assertEqual(self.awake_calls, [ES_CONTINUOUS | ES_SYSTEM_REQUIRED, ES_CONTINUOUS] * 2)
        self.assertEqual(window.statusBar().currentMessage(), "Render queue finished: 3 done, 0 failed.")

    def test_cancel_item_lets_the_rest_run_and_a_failure_never_stops_the_queue(self):
        import threading
        window = self.window()
        self.gates["one.mp4"] = threading.Event()
        self.fail_names.add("two.mp4")
        one, two, three, four = self.add(window, "one.mp4", "two.mp4", "three.mp4", "four.mp4")
        self.assertTrue(window.cancel_queue_item(three["id"]), "A waiting item can be cancelled")
        window.start_render_queue()
        self.assertTrue(self.wait(lambda: self.ran == ["one.mp4"], window))
        self.assertFalse(window.remove_queue_item(one["id"]), "The running item is not removed")
        self.assertTrue(window.cancel_queue_item(one["id"]))
        self.assertTrue(self.wait(lambda: not window._queue_running and not window.job, window))
        self.assertEqual(self.statuses(window), ["cancelled", "failed", "cancelled", "done"])
        self.assertIn("could not be written", two["error"])
        self.assertEqual(self.ran, ["one.mp4", "two.mp4", "four.mp4"])
        # Retry the failed one: it waits again and runs.
        self.fail_names.clear()
        self.assertTrue(window.retry_queue_item(two["id"]))
        window.start_render_queue()
        self.assertTrue(self.wait(lambda: not window._queue_running and not window.job, window))
        self.assertEqual(two["status"], "done")
        self.assertEqual(window.clear_finished_queue_items(), 4)

    def test_the_status_bar_cancel_stops_the_queue(self):
        import threading
        window = self.window()
        self.gates["one.mp4"] = threading.Event()
        self.add(window, "one.mp4", "two.mp4")
        window.start_render_queue()
        self.assertTrue(self.wait(lambda: self.ran == ["one.mp4"], window))
        window.cancel_button.click()
        self.assertTrue(self.wait(lambda: not window.job, window))
        self.app.processEvents()
        self.assertEqual(self.statuses(window), ["cancelled", "waiting"])
        self.assertFalse(window._queue_running)
        self.assertEqual(self.awake_calls[-1], __import__("job_queue").ES_CONTINUOUS)

    def test_move_up_and_down_changes_the_order_it_runs_in(self):
        window = self.window()
        one, two, three = self.add(window, "one.mp4", "two.mp4", "three.mp4")
        self.assertTrue(window.move_queue_item(three["id"], -1))
        self.assertTrue(window.move_queue_item(one["id"], 1))
        self.assertFalse(window.move_queue_item(two["id"], 1), "The last item cannot move down")
        self.assertEqual([item["id"] for item in window.render_queue], [three["id"], one["id"], two["id"]])
        window.start_render_queue()
        self.assertTrue(self.wait(lambda: not window._queue_running and not window.job, window))
        self.assertEqual(self.ran, ["three.mp4", "one.mp4", "two.mp4"])
        self.assertTrue(window.remove_queue_item(one["id"]))
        self.assertNotIn(one, window.render_queue)

    def test_the_queue_survives_a_restart_and_says_what_was_interrupted(self):
        from PySide6.QtWidgets import QDialog, QLabel
        from unittest.mock import patch
        first = self.window()
        one, _two = self.add(first, "one.mp4", "two.mp4")
        first.job_queue.start(one)  # As if Cutroom closed while it ran.
        second = self.window()
        self.assertEqual(self.statuses(second), ["waiting", "waiting"])
        self.assertTrue(second.render_queue[0]["interrupted"])
        self.app.processEvents()
        self.assertIn("was running", second.statusBar().currentMessage())
        seen = []

        def look(dialog):
            seen.extend(label.text() for label in dialog.findChildren(QLabel))
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, "exec", new=look):
            second.show_render_queue()
        self.assertTrue(any("closed while this was running" in text and "Queue -> one.mp4" in text for text in seen),
                        seen)
        second.start_render_queue()
        self.assertTrue(self.wait(lambda: not second._queue_running and not second.job, second))
        self.assertEqual(self.statuses(second), ["done", "done"])
        self.assertEqual(self.ran, ["one.mp4", "two.mp4"], "The frozen project came back from queue.json")

    def test_when_done_close_closes_cutroom_and_nothing_else(self):
        window = self.window()
        with self.assertRaises(ValueError):
            window.set_queue_when_done("shutdown")
        window.set_queue_when_done("close")
        closed = []
        window.close = lambda: closed.append(True)
        self.add(window, "one.mp4")
        window.start_render_queue()
        self.assertTrue(self.wait(lambda: closed, window))
        self.assertEqual(window._queue_when_done, "nothing", "The choice is used once")
        del window.close

    def test_closing_the_window_lets_windows_sleep(self):
        from job_queue import ES_CONTINUOUS
        window = self.window()
        window._queue_awake.hold()
        window.editor.mark_saved()
        window.live_preview.stop()
        window.close()
        self.assertEqual(self.awake_calls[-1], ES_CONTINUOUS)
        self.assertFalse(window._queue_awake.active)


if __name__ == "__main__":
    unittest.main()
