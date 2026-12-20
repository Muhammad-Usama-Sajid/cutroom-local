"""Crash reports (owner's decision X8): capture, a sanitized ZIP, the review dialog, the GitHub issue address.

Nothing here opens a browser or the network (QDesktopServices.openUrl is patched) or touches the real data folder:
every test uses a temporary folder."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QtMsgType
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

import crash_report
from project import Clip, Project, Source

ROOT = Path(__file__).resolve().parents[1]
INFO = {"app": "Cutroom Local 0.5.0", "windows": "Windows 11 (build 26200)", "python": "3.13.0",
        "qt": "Qt 6.12, PySide6 6.12", "ffmpeg": "ffmpeg version 7.1"}
KEY_IN_AI = "sk-FAKEaiFolderKey0123456789"
KEY_IN_SETTINGS = "sk-proj-FAKEsettingsKey987654321"
GOOGLE_KEY = "AIzaSyFAKEgoogleKey1234567890"
RECORDING_BYTES = b"RIFF0000WAVEfmt RECORDING-BYTES-OF-THE-OWNER"


def fake_data_folder(root: Path) -> Path:
    data = root / "data"
    (data / "ai").mkdir(parents=True)
    (data / "ai" / "keys.json").write_text(json.dumps({"openai": KEY_IN_AI}), encoding="utf-8")
    (data / "ai" / "settings.json").write_text(json.dumps({"endpoint": "https://example.invalid"}), encoding="utf-8")
    (data / "extensions" / "asset-hub" / "data").mkdir(parents=True)
    (data / "extensions" / "asset-hub" / "data" / "secrets.json").write_text('{"pexels_key": "EXTSECRET1"}',
                                                                            encoding="utf-8")
    (data / "recordings").mkdir()
    (data / "recordings" / "voice-take-1.wav").write_bytes(RECORDING_BYTES)
    (data / "proxies").mkdir()
    (data / "proxies" / "wedding-proxy.mp4").write_bytes(b"PROXY-BYTES")
    (data / "preferences.json").write_text(json.dumps({
        "gpu_mode": "auto", "openai_api_key": KEY_IN_SETTINGS, "access_token": "plain-token-value",
        "note": f"uses {GOOGLE_KEY} from C:\\Users\\Haider\\Videos\\wedding.mp4"}), encoding="utf-8")
    (data / "shortcuts.json").write_text(json.dumps({"keyboard_shortcuts": "Ctrl+Alt+K"}), encoding="utf-8")
    (data / "cutroom.log").write_text(
        "2026-11-12 INFO started\n"
        "2026-11-12 INFO imported C:\\Users\\Haider\\Videos\\wedding.mp4\n"
        "2026-11-12 ERROR request failed: Authorization: Bearer abcdefSECRET123456\n"
        "2026-11-12 INFO mail haider@example.com\n", encoding="utf-8")
    (data / "crashes").mkdir()
    (data / "crashes" / "last-error.txt").write_text(
        "Traceback (most recent call last):\n  File \"C:\\Users\\Haider\\cutroom\\x.py\", line 1\n"
        f"ValueError: bad key {KEY_IN_SETTINGS}\n", encoding="utf-8")
    return data


def fake_project() -> Project:
    project = Project.new("Haider's wedding film")
    project.sources.append(Source("s1", "C:\\Users\\Haider\\recordings\\voice-take-1.wav", "voice-take-1.wav",
                                  "Audio", 5000, False, True, transcript=[[0, 1000, "my secret words"]]))
    project.clips.append(Clip("c1", "s1", "a1", 0, 0, 5000))
    return project


def zip_texts(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as bundle:
        return {name: bundle.read(name) for name in bundle.namelist()}


class ScrubTests(unittest.TestCase):
    def test_keys_tokens_mail_user_and_media_names_are_removed(self):
        text = (f"key {KEY_IN_AI} and {GOOGLE_KEY}; Authorization: Bearer abc.def-ghi123; ghp_abcdefghij0123456789; "
                "password=hunter2 api_key: 'q1w2e3' at C:\\Users\\Haider\\Desktop\\holiday.MOV, "
                "mail haider@example.com, opaque Zx9QpL0mN3vB7cX1aS5dF8gH2jK4lQ6wE0rT")
        clean = crash_report.scrub(text)
        for secret in (KEY_IN_AI, GOOGLE_KEY, "abc.def-ghi123", "ghp_", "hunter2", "q1w2e3", "Haider", "holiday",
                       "haider@example.com", "Zx9QpL0mN3vB7cX1aS5dF8gH2jK4lQ6wE0rT"):
            self.assertNotIn(secret, clean)
        self.assertIn("C:\\Users\\<user>\\Desktop\\<media>.mov", clean)

    def test_ordinary_text_stays_readable(self):
        text = "Clip added at 00:01:02 on V1; keyboard_shortcuts saved; main_window.py line 120"
        self.assertEqual(crash_report.scrub(text), text)

    def test_settings_fields_named_like_secrets_are_dropped(self):
        clean = crash_report.scrub_settings({"gpu_mode": "auto", "openai_api_key": "x", "token": "y",
                                             "nested": {"client_secret": "z", "list": ["Bearer abcdef123456"]},
                                             "keyboard_shortcuts": "Ctrl+K", "add_keyframe": "K"})
        self.assertEqual(clean, {"gpu_mode": "auto", "nested": {"list": ["Bearer <removed>"]},
                                 "keyboard_shortcuts": "Ctrl+K", "add_keyframe": "K"})


class ReportPrivacyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-crash-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.data = fake_data_folder(self.root)

    def test_the_zip_has_no_key_no_recording_no_media_and_no_personal_text(self):
        report = crash_report.collect(self.data, project=fake_project(), info=INFO)
        target = crash_report.save_zip(report, self.root / "out")
        members = zip_texts(target)
        self.assertEqual(sorted(members), ["README.txt", "log-tail.txt", "project-shape.json", "settings.json",
                                           "summary.txt", "traceback.txt"])
        everything = b"\n".join(members.values())
        names = "\n".join(members)
        for secret in (KEY_IN_AI, KEY_IN_SETTINGS, GOOGLE_KEY, "plain-token-value", "EXTSECRET1", "abcdefSECRET",
                       "haider@example.com", "Haider", "wedding", "voice-take", "my secret words"):
            self.assertNotIn(secret.encode(), everything, secret)
        self.assertNotIn(b"RECORDING-BYTES", everything)
        self.assertNotIn(b"PROXY-BYTES", everything)
        for name in ("keys.json", "secrets.json", ".wav", ".mp4", "ai/"):
            self.assertNotIn(name, names)
        self.assertIn(b"ValueError: bad key", members["traceback.txt"])
        self.assertIn(b"imported C:\\Users\\<user>\\Videos\\<media>.mp4", members["log-tail.txt"])
        settings = json.loads(members["settings.json"])
        self.assertEqual(settings["preferences.json"]["gpu_mode"], "auto")
        self.assertNotIn("openai_api_key", settings["preferences.json"])
        self.assertEqual(settings["shortcuts.json"], {"keyboard_shortcuts": "Ctrl+Alt+K"})

    def test_the_project_is_counts_and_track_names_only(self):
        report = crash_report.collect(self.data, project=fake_project(), info=INFO)
        shape = json.loads(dict(report.files)["project-shape.json"])
        self.assertEqual(shape["media"], 1)
        self.assertEqual(shape["media_by_kind"], {"Audio": 1})
        self.assertEqual(shape["media_with_transcript"], 1)
        self.assertEqual(shape["clips"], 1)
        self.assertEqual([track["name"] for track in shape["tracks"]], ["V1", "V2", "A1", "A2"])
        self.assertEqual(sum(track["clips"] for track in shape["tracks"]), 1)
        self.assertNotIn("path", json.dumps(shape))

    def test_the_log_tail_keeps_only_the_last_lines(self):
        (self.data / "cutroom.log").write_text("".join(f"line {number}\n" for number in range(1000)), encoding="utf-8")
        report = crash_report.collect(self.data, info=INFO, log_lines=5)
        self.assertEqual(dict(report.files)["log-tail.txt"].decode().split(), [
            "line", "995", "line", "996", "line", "997", "line", "998", "line", "999"])
        self.assertNotIn("project-shape.json", report.names())

    def test_the_issue_address_carries_a_short_summary_only(self):
        report = crash_report.collect(self.data, project=fake_project(), info=INFO)
        address = crash_report.issue_url(report.summary)
        parts = urlsplit(address)
        self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", crash_report.ISSUES_URL)
        query = parse_qs(parts.query)
        self.assertEqual(sorted(query), ["body", "title"])
        title, body = query["title"][0], query["body"][0]
        self.assertTrue(title.startswith("Crash: ValueError: bad key"))
        self.assertIn("Cutroom Local 0.5.0", body)
        self.assertIn("attach it here by hand", body)
        self.assertLessEqual(len(body), crash_report.BODY_LIMIT)
        for secret in (KEY_IN_SETTINGS, "Haider", "imported", "gpu_mode", "PK\x03\x04"):
            self.assertNotIn(secret, address + title + body)


class CaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-crash-")
        self.addCleanup(self.temporary.cleanup)
        self.data = Path(self.temporary.name) / "data"
        self.folder = crash_report.crash_folder(self.data)
        self.folder.mkdir(parents=True)
        self.hooks = (sys.excepthook, threading.excepthook)
        self.addCleanup(self.check_hooks)  # Registered first, so it runs after each test's guard.close().

    def check_hooks(self):
        self.assertEqual((sys.excepthook, threading.excepthook), self.hooks, "close() restores the hooks")

    @staticmethod
    def dead_pid() -> int:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait(30)
        return process.pid

    def test_a_marker_left_by_a_dead_run_is_offered_once(self):
        pid = self.dead_pid()
        (self.folder / f"running-{pid}.json").write_text(json.dumps({"pid": pid, "started": "2026-11-12T09:00:00",
                                                                     "version": "0.5.0"}), encoding="utf-8")
        (self.folder / f"native-{pid}.txt").write_text("Windows fatal exception: access violation\n", encoding="utf-8")
        guard = crash_report.install(self.data, qt=False)
        self.addCleanup(guard.close)
        self.assertEqual(guard.previous["pid"], pid)
        self.assertTrue(guard.previous["native"])
        self.assertFalse((self.folder / f"running-{pid}.json").exists())
        self.assertIn("access violation", (self.folder / "native-last-crash.txt").read_text(encoding="utf-8"))
        self.assertTrue(guard.marker.exists())
        opened = []

        def press_save(box):
            box.buttons()[0].click()  # "Save a Crash Report..."
            return 0
        with mock.patch.object(QMessageBox, "exec", press_save):
            self.assertTrue(crash_report.offer_previous_crash(None, self.data, lambda: opened.append(1)))
            self.assertFalse(crash_report.offer_previous_crash(None, self.data, lambda: opened.append(2)))
        self.assertEqual(opened, [1])
        report = crash_report.collect(self.data, info=INFO)
        self.assertIn(b"access violation", dict(report.files)["native-crash.txt"])

    def test_a_normal_exit_leaves_nothing_to_offer_and_a_running_window_is_not_a_crash(self):
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(sleeper.wait, 30)
        self.addCleanup(sleeper.kill)
        (self.folder / f"running-{sleeper.pid}.json").write_text(json.dumps({"pid": sleeper.pid}), encoding="utf-8")
        guard = crash_report.install(self.data, qt=False)
        self.assertIsNone(guard.previous)
        guard.close()
        self.assertFalse(guard.marker.exists())
        self.assertFalse(guard.native_path.exists())
        self.assertTrue((self.folder / f"running-{sleeper.pid}.json").exists())
        again = crash_report.install(self.data, qt=False)
        again.close()
        self.assertIsNone(again.previous)
        self.assertIsNone(crash_report.pending_crash(self.data))

    def test_an_uncaught_error_is_logged_and_shows_the_message_once(self):
        shown = []
        guard = crash_report.install(self.data, notify=shown.append, qt=False)
        self.addCleanup(guard.close)
        with mock.patch.object(sys, "__stderr__", None), self.assertLogs("cutroom", "ERROR") as logged:
            try:
                raise ValueError("boom in a slot")
            except ValueError as error:
                sys.excepthook(type(error), error, error.__traceback__)
                sys.excepthook(type(error), error, error.__traceback__)  # A repeat within a minute: no second box.
        self.app.processEvents()
        self.assertEqual(len(logged.records), 2, "every error is logged, even when no message shows")
        self.assertEqual(len(shown), 1)
        self.assertIn("ValueError: boom in a slot", shown[0])
        self.assertIn("boom in a slot", (self.folder / "last-error.txt").read_text(encoding="utf-8"))

    def test_an_error_in_a_thread_is_recorded_and_reaches_the_window_thread(self):
        shown = []
        guard = crash_report.install(self.data, notify=shown.append, qt=False)
        self.addCleanup(guard.close)

        def fail():
            raise RuntimeError("worker broke")
        worker = threading.Thread(target=fail, name="render-worker")
        with self.assertLogs("cutroom", "ERROR") as logged:
            worker.start()
            worker.join(30)
        self.assertIn("worker broke", logged.output[0])
        self.app.processEvents()
        self.assertEqual(len(shown), 1)
        text = (self.folder / "last-error.txt").read_text(encoding="utf-8")
        self.assertIn("thread render-worker", text)
        self.assertIn("RuntimeError: worker broke", text)

    def test_a_fatal_qt_message_is_written_before_qt_ends_the_process(self):
        guard = crash_report.install(self.data, qt=True)
        self.addCleanup(guard.close)
        with mock.patch.object(sys, "__stderr__", None), self.assertLogs("cutroom", "ERROR"):
            guard._qt_message(QtMsgType.QtFatalMsg, None, "QPainter broke")
        self.assertIn("Qt fatal message: QPainter broke", guard.native_path.read_text(encoding="utf-8"))
        self.assertIn("QPainter broke", (self.folder / "last-error.txt").read_text(encoding="utf-8"))

    def test_a_real_native_crash_is_found_at_the_next_start(self):
        script = ("import sys; sys.path.insert(0, sys.argv[2]); import crash_report; "
                  "crash_report.install(sys.argv[1], qt=False); import faulthandler; faulthandler._sigsegv()")
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.data), str(ROOT)], env=environment,
                                capture_output=True, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        guard = crash_report.install(self.data, qt=False)
        self.addCleanup(guard.close)
        self.assertIsNotNone(guard.previous)
        self.assertTrue(guard.previous["native"])
        dump = (self.folder / "native-last-crash.txt").read_text(encoding="utf-8")
        self.assertIn("Fatal Python error", dump)
        self.assertIsNotNone(crash_report.pending_crash(self.data))

    def test_the_error_message_offers_the_crash_report(self):
        opened = []
        with mock.patch.object(QMessageBox, "exec", lambda box: box.buttons()[0].click()):
            crash_report.show_error(None, lambda: opened.append(True))
        self.assertEqual(opened, [True])
        with mock.patch.object(QMessageBox, "exec", lambda box: 0):
            crash_report.show_error(None, lambda: opened.append(False))
        self.assertEqual(opened, [True])


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-crash-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.data = fake_data_folder(self.root)
        self.report = crash_report.collect(self.data, project=fake_project(), info=INFO)

    def dialog(self):
        dialog = crash_report.CrashReportDialog(self.report, data_dir=self.data, folder=self.root / "chosen")
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_the_dialog_lists_every_file_with_its_size_and_shows_its_text(self):
        with mock.patch.object(QDesktopServices, "openUrl") as opened:
            dialog = self.dialog()
        opened.assert_not_called()
        rows = [(dialog.table.item(row, 0).text(), dialog.table.item(row, 1).text())
                for row in range(dialog.table.rowCount())]
        self.assertEqual([name for name, _size in rows], self.report.names())
        sizes = dict(rows)
        self.assertEqual(sizes["summary.txt"], f"{len(dict(self.report.files)['summary.txt'])} bytes")
        index = self.report.names().index("traceback.txt")
        dialog.table.selectRow(index)
        self.assertIn("ValueError: bad key", dialog.viewer.toPlainText())
        labels = " ".join(label.text() for label in dialog.findChildren(QLabel))
        self.assertIn("visible only to the repository's members", labels)
        self.assertIn("Nothing is sent anywhere", labels)
        self.assertFalse((self.root / "chosen").exists(), "nothing is written before Save ZIP")

    def test_save_writes_exactly_the_reviewed_files_to_the_chosen_folder(self):
        dialog = self.dialog()
        dialog.save_button.click()
        self.assertIsNotNone(dialog.saved)
        self.assertEqual(dialog.saved.parent, self.root / "chosen")
        self.assertEqual(zip_texts(dialog.saved), dict(self.report.files))
        self.assertIn("Nothing was sent", dialog.status.text())

    def test_the_github_button_only_opens_the_issue_page_when_pressed(self):
        dialog = self.dialog()
        with mock.patch.object(QDesktopServices, "openUrl") as opened:
            dialog.issue_button.click()
        opened.assert_called_once()
        address = opened.call_args[0][0].toString()
        self.assertTrue(address.startswith(crash_report.ISSUES_URL + "?"))
        self.assertNotIn("Haider", address)
        self.assertFalse((self.root / "chosen").exists(), "the issue button never writes or sends the ZIP")


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-crash-window-")
        cls.data = fake_data_folder(Path(cls.temporary.name))
        from main_window import MainWindow
        cls.window = MainWindow(data_dir=cls.data, offer_recovery=False)

    @classmethod
    def tearDownClass(cls):
        cls.window.editor.mark_saved()
        cls.window.close()
        cls.window.deleteLater()
        cls.app.processEvents()
        cls.temporary.cleanup()

    def test_help_save_a_crash_report_opens_the_review_with_a_clean_report(self):
        help_menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "Help")
        action = next(item for item in help_menu.actions() if item.text() == "Save a Crash Report...")
        seen = []
        with mock.patch.object(crash_report.CrashReportDialog, "exec", lambda dialog: seen.append(dialog.report)), \
                mock.patch.object(crash_report, "ffmpeg_version", return_value="ffmpeg version test"), \
                mock.patch.object(QDesktopServices, "openUrl") as opened:
            action.trigger()
        opened.assert_not_called()
        self.assertEqual(len(seen), 1)
        self.assertIn("project-shape.json", seen[0].names())
        everything = b"\n".join(data for _name, data in seen[0].files)
        for secret in (KEY_IN_AI, KEY_IN_SETTINGS, GOOGLE_KEY, "EXTSECRET1"):
            self.assertNotIn(secret.encode(), everything)

    def test_main_uses_the_window_data_folder_and_routes_errors_to_the_window(self):
        import main
        with mock.patch.dict(os.environ, {"CUTROOM_DATA_DIR": str(self.data)}):
            self.assertEqual(main.data_folder(), self.data.resolve())
        window_ref = [self.window]
        guard = main.start_crash_capture(self.data, window_ref)
        self.addCleanup(guard.close)
        calls = []
        with mock.patch.object(crash_report, "show_error", lambda parent, open_report: calls.append(parent)):
            guard.notify("Traceback ...")
        self.assertEqual(calls, [self.window])


class WorkerCrashTests(unittest.TestCase):
    """Plan v2 B1: a crash in a worker thread, a crash of a worker PROCESS reported to its parent, and the last
    command-journal lines in the report."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-crash-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.data = self.root / "data"
        self.folder = crash_report.crash_folder(self.data)
        self.folder.mkdir(parents=True)

    def test_an_error_in_a_qthread_is_recorded_as_a_worker_thread_not_the_window(self):
        from PySide6.QtCore import QThread
        guard = crash_report.install(self.data, qt=False)
        self.addCleanup(guard.close)

        class Worker(QThread):
            def run(self):
                raise RuntimeError("qt worker broke")
        worker = Worker()
        with self.assertLogs("cutroom", "ERROR"):
            worker.start()
            worker.wait(30000)
        text = (self.folder / "last-error.txt").read_text(encoding="utf-8")
        self.assertIn("RuntimeError: qt worker broke", text)
        self.assertIn("(worker thread", text.splitlines()[0])
        self.assertNotIn("(window)", text)

    def test_a_native_crash_in_a_worker_thread_names_that_thread_at_the_next_start(self):
        script = ("import sys, threading; sys.path.insert(0, sys.argv[2]); import crash_report; "
                  "crash_report.install(sys.argv[1], qt=False); import ctypes\n"
                  # A real access violation: faulthandler._sigsegv() only raises a signal, and on Windows the
                  # C runtime then exits with code 3 before anything is written.
                  "def crash_in_render_worker():\n    ctypes.c_int.from_address(0).value\n"
                  "worker = threading.Thread(target=crash_in_render_worker, name='render-worker')\n"
                  "worker.start(); worker.join()\n")
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.data), str(ROOT)], env=environment,
                                capture_output=True, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        guard = crash_report.install(self.data, qt=False)
        self.addCleanup(guard.close)
        dump = (self.folder / "native-last-crash.txt").read_text(encoding="utf-8")
        self.assertIn("Windows fatal exception: access violation", dump)
        current = dump[dump.index("Current thread"):]
        self.assertIn("crash_in_render_worker", current.split("\n\n")[0], "the crashing thread's own stack")

    def test_exit_codes_are_said_in_words(self):
        self.assertIn("access violation", crash_report.exit_text(3221225477))
        self.assertIn("access violation", crash_report.exit_text(-1073741819))  # The same code, signed.
        self.assertIn("stack overflow", crash_report.exit_text(0xC00000FD))
        self.assertIn("native crash", crash_report.exit_text(0xC0000420))
        self.assertEqual(crash_report.exit_text(0), "it ended normally")
        self.assertEqual(crash_report.exit_text(7), "it ended with error code 7")
        self.assertEqual(crash_report.exit_text(None), "still running or stopped")

    def test_a_job_worker_that_crashes_is_reported_back_to_its_parent(self):
        import threading as _threading
        import headless
        fake = self.root / "worker" / "fake_cli.py"
        fake.parent.mkdir()
        fake.write_text("import ctypes\nprint('worker started', flush=True)\nctypes.c_int.from_address(0).value\n",
                        encoding="utf-8")  # A real access violation (exit code 0xC0000005).
        run = headless.subprocess_runner(data_dir=self.data, poll_s=0.05)
        with mock.patch.object(headless, "CLI_SCRIPT", fake), self.assertLogs("cutroom", "ERROR"), \
                self.assertRaises(RuntimeError) as raised:
            run("transcribe", {}, lambda *_args: None, _threading.Event())
        message = str(raised.exception)
        self.assertIn("access violation", message)
        self.assertIn("Windows fatal exception: access violation", message,
                      "the worker's native stack reached the parent")
        self.assertIn("fake_cli.py", message)
        recorded = (self.folder / crash_report.CHILD_CRASH_FILE).read_text(encoding="utf-8")
        self.assertIn("job worker (transcribe)", recorded)
        self.assertIn("Windows fatal exception", recorded)
        report = crash_report.collect(self.data, info=INFO)
        child = dict(report.files)["child-crash.txt"].decode("utf-8")
        self.assertIn("access violation", child)
        self.assertIn("worker started", child)

    def write_journal(self, name: str, lines: list) -> Path:
        folder = self.data / "journal" / "commands"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.jsonl"
        path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
        return path

    def test_the_report_has_the_last_journal_lines_cleaned(self):
        transcript = "the quick brown fox jumps over the lazy dog in my secret words"
        clip_id = "0123456789abcdef0123456789abcdef"
        lines = [{"phase": "base", "time": 1763100000.0, "project_id": "p1", "name": "Haider's wedding film",
                  "revision": 4, "file": "C:\\Users\\Haider\\Videos\\wedding.cutroom", "size": 10, "mtime_ns": 1,
                  "project": {"name": "Haider's wedding film", "secret": KEY_IN_SETTINGS}}]
        for seq in range(1, 31):
            lines.append({"phase": "before", "seq": seq, "time": 1763100000.0 + seq, "command": "text.replace",
                          "args": {"text": transcript, "api_key": KEY_IN_SETTINGS, "clip_id": clip_id,
                                   "path": "C:\\Users\\Haider\\Videos\\wedding.mp4", "at_ms": 1200 + seq,
                                   "ranges": [[0, 1], [2, 3], [4, 5]], "style": {"a": 1, "b": 2}, "ripple": True},
                          "source": "ui", "revision": 4 + seq, "group": "", "group_new": False, "big": []})
            lines.append({"phase": "after", "seq": seq, "time": 1763100000.5 + seq, "ok": seq != 30,
                          "error": f"bad key {GOOGLE_KEY} for haider@example.com" if seq == 30 else "",
                          "revision": 5 + seq, "changed": True, "ids": []})
        path = self.write_journal("p1", lines)
        with open(path, "a", encoding="utf-8") as stream:
            stream.write('{"phase": "before", "seq": 31, "comm')  # A torn last line (a crash while writing).
        older = self.write_journal("p0", [{"phase": "before", "seq": 1, "time": 1.0, "command": "older.project",
                                           "args": {}, "source": "ui"}])
        os.utime(older, (1, 1))
        report = crash_report.collect(self.data, info=INFO, journal_lines=10)
        tail = dict(report.files)["journal-tail.txt"].decode("utf-8")
        rows = tail.strip().splitlines()
        self.assertEqual(len(rows), 10, tail)
        self.assertEqual(rows[-1], "(a damaged or unfinished line)")
        self.assertIn("#30 failed: bad key <removed> for <email>", tail)
        self.assertIn("#29 start text.replace from ui:", tail)
        self.assertIn('text="the quick brown..." (62 characters)', tail)
        for kept in ("at_ms=1229", "clip_id=id 01234567", "path=<path>", "ranges=[3 items]", "style={2 fields}",
                     "ripple=true", "done, changed the project (revision 34)"):
            self.assertIn(kept, tail)
        for secret in ("fox", "secret words", "api_key", KEY_IN_SETTINGS, GOOGLE_KEY, "Haider", "haider",
                       "wedding", "older.project", "#1 "):
            self.assertNotIn(secret, tail, secret)
        self.assertIn(b"transcript text beyond a few words", dict(report.files)["README.txt"])

    def test_the_journal_base_line_keeps_only_the_revision(self):
        self.write_journal("p1", [{"phase": "base", "time": 1763100000.0, "name": "Haider's wedding film",
                                   "revision": 7, "file": "C:\\Users\\Haider\\Videos\\wedding.cutroom",
                                   "project": {"name": "Haider's wedding film"}},
                                  {"phase": "gap", "time": 1763100001.0}])
        tail = crash_report.journal_tail(self.data)
        self.assertIn("journal starts (project revision 7)", tail)
        self.assertIn("the journal lost lines here", tail)
        self.assertNotIn("wedding", tail)
        self.assertEqual(crash_report.journal_tail(self.root / "nothing-here"), "")


if __name__ == "__main__":
    unittest.main()
