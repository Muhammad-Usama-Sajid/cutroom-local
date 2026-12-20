"""Edit videos overnight (vidu_overnight.py; the owner, 18 Nov 2026: "I need to give collective videos over night to
edit" - "I need that now"): a saved queue, the dialog, and the loop through the real window - each video in a new
project, its words sent to the Vidu chat, the edit run to its end, the project saved, the MP4 exported and checked,
REPORT.md written; a failed video does not stop the others, and a restart goes on with the videos left."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

import media_engine
import vidu_overnight


def make_video(path: Path) -> Path:
    ffmpeg, _probe = media_engine.discover_tools()
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2", "-f", "lavfi",
                    "-i", "sine=frequency=440:sample_rate=48000:duration=2", "-map", "0:v", "-map", "1:a", "-c:v",
                    "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)],
                   check=True, capture_output=True, timeout=120)
    return path


class StoreTests(unittest.TestCase):
    def test_the_queue_is_saved_and_goes_on_with_the_videos_left(self):
        with tempfile.TemporaryDirectory() as folder:
            store = vidu_overnight.QueueStore(folder)
            store.set_queue([("a.mp4", "make a short"), ("b.mp4", "  calm   edit ")], Path(folder) / "out")
            self.assertEqual([item["words"] for item in store.items], ["make a short", "calm edit"])
            store.update(store.items[0]["id"], status=vidu_overnight.DONE)
            store.update(store.items[1]["id"], status="editing")  # Cutroom stopped while it was being edited.
            again = vidu_overnight.QueueStore(folder)
            self.assertEqual([item["file"] for item in again.left()], ["b.mp4"], "it starts again")
            self.assertEqual(again.output, str(Path(folder) / "out"))


class InFolderTests(unittest.TestCase):
    """Request 133: a video put in 'Cutroom In' is edited with no words into 'Cutroom Out'."""

    def test_a_new_video_is_taken_once_it_stops_growing_and_only_once(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inbox, out = root / "Cutroom In", root / "Cutroom Out"
            inbox.mkdir()
            store = vidu_overnight.QueueStore(root / "data")
            watch = vidu_overnight.InFolder(inbox, store)
            video = inbox / "IMG_1.MOV"
            video.write_bytes(b"x" * 100)
            (inbox / "notes.txt").write_text("not a video", encoding="utf-8")
            with mock.patch.object(vidu_overnight, "out_folder", return_value=out):
                self.assertEqual(watch.take(), [], "first look: it may still be copying")
                video.write_bytes(b"x" * 200)
                self.assertEqual(watch.take(), [], "it grew: still copying")
                [item] = watch.take()
                self.assertEqual(watch.take(), [], "never twice")
            self.assertEqual((item["file"], item["words"], item["output"]), (str(video), "", str(out)))
            again = vidu_overnight.QueueStore(root / "data")
            self.assertEqual([entry["file"] for entry in again.left()], [str(video)], "kept over a restart")
            self.assertTrue(again.has(video))

    def test_the_window_turns_it_on_starts_the_runner_and_remembers_it(self):
        app = QApplication.instance() or QApplication([])
        import main_window
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:  # The window keeps its log open.
            root = Path(folder)
            window = main_window.MainWindow(data_dir=root / "data", offer_recovery=False)
            self.addCleanup(window.close)
            inbox, out = root / "Cutroom In", root / "Cutroom Out"
            started = []
            with mock.patch.object(vidu_overnight, "in_folder", return_value=inbox), \
                    mock.patch.object(vidu_overnight, "out_folder", return_value=out), \
                    mock.patch.object(vidu_overnight.Runner, "start", lambda runner: started.append(runner) or True):
                window.toggle_in_folder(True)
                self.assertTrue(inbox.is_dir() and out.is_dir())
                (inbox / "talk.mp4").write_bytes(b"v" * 50)
                window._look_in_folder()
                window._look_in_folder()
                app.processEvents()
            self.assertEqual(len(started), 1, "the runner starts on the new video")
            self.assertTrue(window.in_folder_action.isChecked())
            self.assertTrue(json.loads((root / "data" / "in_folder.json").read_text(encoding="utf-8"))["on"])
            window.toggle_in_folder(False)
            self.assertFalse(window._in_timer.isActive())
            self.assertIn("edit_every_video_put_in_cutroom_in", __import__("ui_command_catalog").UI_COMMANDS)


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_videos_without_words_start_and_get_the_standing_order(self):
        # Request 133 (1 Dec 2026): he only puts the video in. Before, Start refused: "Say what to make".
        with tempfile.TemporaryDirectory() as folder:
            store = vidu_overnight.QueueStore(folder)
            dialog = vidu_overnight.OvernightDialog(store, str(Path(folder) / "out"))
            self.addCleanup(dialog.deleteLater)
            dialog.add_videos(["one.mp4"])
            dialog._start()
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
            self.assertEqual([item["words"] for item in vidu_overnight.QueueStore(folder).items], [""])
        self.assertEqual(vidu_overnight.words_for(""), vidu_overnight.STANDING_ORDER)
        self.assertEqual(vidu_overnight.words_for("  no   music "), "no music")
        from edit_brief import parse_instruction
        read = parse_instruction(vidu_overnight.STANDING_ORDER)
        for intent in ("audio_cleanup", "clean_talk", "transitions", "captions", "background_blur", "color_grade",
                       "motion_graphics", "broll"):
            self.assertIn(intent, read.intents)
        self.assertNotEqual(read.energy, "calm", "the first proof run: 'soft fade' made the whole edit calm")

    def test_each_video_takes_its_own_words_else_the_words_for_all(self):
        with tempfile.TemporaryDirectory() as folder:
            store = vidu_overnight.QueueStore(folder)
            dialog = vidu_overnight.OvernightDialog(store, str(Path(folder) / "out"))
            self.addCleanup(dialog.deleteLater)
            dialog._start()
            self.assertIn("at least one video", dialog.left_label.text())
            dialog.add_videos(["one.mp4", "two.mov"])
            dialog.table.item(1, 1).setText("a calm minimal edit")
            dialog.words.setPlainText("complete edit, colouring, voice and animation")
            self.assertEqual(dialog.queue(), [("one.mp4", "complete edit, colouring, voice and animation"),
                                              ("two.mov", "a calm minimal edit")])
            dialog._start()
            self.assertEqual(len(vidu_overnight.QueueStore(folder).items), 2, "Start saves the queue")


class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.temporary = tempfile.TemporaryDirectory(prefix="cutroom-overnight-")
        cls.root = Path(cls.temporary.name)
        cls.videos = [make_video(cls.root / "first talk.mp4"), make_video(cls.root / "second talk.mp4")]

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_every_video_is_edited_saved_exported_checked_and_reported(self):
        import main_window
        data = self.root / "appdata"
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        store = vidu_overnight.QueueStore(data)
        missing = self.root / "missing.mp4"
        store.set_queue([(self.videos[0], ""), (missing, "anything"),
                         (self.videos[1], "a calm minimal edit")], self.root / "out")
        window.vidu.show_chat()  # The chat is built when it is first shown (the runner shows it for each video).
        chat = window.vidu.chat
        sent = []

        def fake_send(words):  # The chat's edit: busy, then done a moment later (the real one runs Complete Edit).
            sent.append((words, [source.name for source in window.editor.project.sources]))
            chat.busy = True
            window.editor.set_timeline_range(0, 500)  # The edit changes the project (a real one applies its plan).
            QTimer.singleShot(60, lambda: setattr(chat, "busy", False))
            return object()

        def fake_export(project, out):
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(self.videos[0], out)
            return {"mp4": str(out), "black_frames": [], "lufs": -14.0, "peak": -1.2, "seconds": 2.0,
                    "size": "160 x 90", "soft_picture": [[19.5, 52.5]] if "first" in out.name else []}
        runner = vidu_overnight.Runner(window, store, poll_ms=20)
        finished = []
        runner.finished.connect(lambda: finished.append(True))
        with mock.patch.object(chat, "send", side_effect=fake_send), \
                mock.patch.object(vidu_overnight, "export_and_check", side_effect=fake_export):
            self.assertTrue(runner.start())
            end = time.monotonic() + 60
            while not finished and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertTrue(finished, "the queue finished")
        self.assertEqual([words for words, _names in sent], [vidu_overnight.STANDING_ORDER, "a calm minimal edit"],
                         "a video with no words gets his standing order")
        self.assertEqual([names for _words, names in sent], [["first talk.mp4"], ["second talk.mp4"]],
                         "each video in its own new project")
        statuses = [(Path(item["file"]).name, item["status"]) for item in vidu_overnight.QueueStore(data).items]
        self.assertEqual(statuses, [("first talk.mp4", "done"), ("missing.mp4", "failed"),
                                    ("second talk.mp4", "done")], "a failed video does not stop the others")
        out = self.root / "out"
        self.assertTrue((out / "first talk - Vidu.cutroom").is_file())
        self.assertTrue((out / "second talk - Vidu.mp4").is_file())
        report = (out / "REPORT.md").read_text(encoding="utf-8")
        for words in ("first talk.mp4", "second talk.mp4", "missing.mp4", "FAILED", "a calm minimal edit",
                      "-14.0 LUFS"):
            self.assertIn(words, report)
        self.assertIn("| Black flashes | Blurred speaker | Loudness |", report)
        self.assertIn("| none | 19.5-52.5 s | -14.0 LUFS", report, "the first video's blurred speaker")
        self.assertIn("| none | none | -14.0 LUFS", report, "the second video's sharp speaker")

    def run_slow_queue(self, data, *, stops: bool):
        """Two videos; the first edit is still running when its time is up. ``stops``: it ends when cancelled."""
        import main_window
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        store = vidu_overnight.QueueStore(data)
        store.set_queue([(self.videos[0], ""), (self.videos[1], "")], self.root / f"out-{data.name}")
        window.vidu.show_chat()
        chat = window.vidu.chat
        sent, cancelled = [], []
        now = [0.0]  # The runner's clock: time passes only where the test says (never the PC's speed).

        def fake_send(words):
            sent.append((Path(window.editor.project.sources[0].path).name, chat.busy))
            chat.busy = len(sent) == 1  # The first edit runs on; the second ends at once.
            window.editor.set_timeline_range(0, 500)  # The edit changes the project.
            if len(sent) == 1:
                QTimer.singleShot(100, lambda: now.__setitem__(0, now[0] + vidu_overnight.EDIT_LIMIT_S + 1))
            return object()

        def cancel_job():
            cancelled.append(len(sent))
            if stops:
                QTimer.singleShot(150, lambda: setattr(chat, "busy", False))
            else:  # It runs on: the wait for it ends.
                QTimer.singleShot(150, lambda: now.__setitem__(0, now[0] + vidu_overnight.STOP_WAIT_S + 1))
        runner = vidu_overnight.Runner(window, store, poll_ms=20, clock=lambda: now[0])
        finished = []
        runner.finished.connect(lambda: finished.append(True))
        with mock.patch.object(chat, "send", side_effect=fake_send), \
                mock.patch.object(window.auto_edit, "cancel_job", side_effect=cancel_job), \
                mock.patch.object(vidu_overnight, "export_and_check", return_value={"mp4": "x.mp4"}):
            self.assertTrue(runner.start())
            end = time.monotonic() + 30
            while not finished and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertTrue(finished, "the queue finished")
        return sent, cancelled, [item["status"] for item in vidu_overnight.QueueStore(data).items]

    def test_a_video_over_its_time_is_stopped_before_the_next_starts(self):
        # The proof run of 1 Dec 2026: IMG_7232 ran past the hour, IMG_7233 started while it still ran, and the old
        # edit's result was saved as IMG_7233's.
        sent, cancelled, statuses = self.run_slow_queue(self.root / "data-stops", stops=True)
        self.assertEqual(cancelled, [1], "the running edit was stopped")
        self.assertEqual(sent, [("first talk.mp4", False), ("second talk.mp4", False)],
                         "the next video started only once the window was idle")
        self.assertEqual(statuses, ["failed", "done"])

    def test_a_review_over_the_time_is_stopped_and_the_finished_edit_kept(self):
        # Proof run 2, 1 Dec 2026: the edit was on the timeline after 45 minutes; Claude's review of it would run
        # past the cap, and the whole video was going to be marked failed.
        import main_window
        data = self.root / "data-review"
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        store = vidu_overnight.QueueStore(data)
        store.set_queue([(self.videos[0], "")], self.root / "out-review")
        window.vidu.show_chat()
        chat = window.vidu.chat
        review = {"on": False, "stopped": 0}

        now = [0.0]

        def fake_send(words):  # The edit is applied at once; then the review runs on past the time.
            review["on"] = True
            window.editor.set_timeline_range(0, 500)
            QTimer.singleShot(100, lambda: now.__setitem__(0, now[0] + vidu_overnight.EDIT_LIMIT_S + 1))
            return object()

        def stop():
            review["stopped"] += 1
            QTimer.singleShot(100, lambda: review.update(on=False))
        exported = []
        runner = vidu_overnight.Runner(window, store, poll_ms=20, clock=lambda: now[0])
        finished = []
        runner.finished.connect(lambda: finished.append(True))
        with mock.patch.object(chat, "send", side_effect=fake_send), \
                mock.patch.object(window.vidu, "reviewing", lambda: review["on"]), \
                mock.patch.object(window.vidu, "review", SimpleNamespace(stop=stop)), \
                mock.patch.object(vidu_overnight, "export_and_check",
                                  side_effect=lambda project, out: exported.append(out) or {"mp4": str(out)}):
            self.assertTrue(runner.start())
            end = time.monotonic() + 30
            while not finished and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertTrue(finished, "the queue finished")
        self.assertEqual(review["stopped"], 1, "the review was stopped")
        [item] = vidu_overnight.QueueStore(data).items
        self.assertEqual(item["status"], "done", "the finished edit is kept")
        self.assertTrue(item["review"].startswith("stopped:"), item["review"])
        self.assertEqual(len(exported), 1)
        self.assertTrue((self.root / "out-review" / "first talk - Vidu.cutroom").is_file())

    def test_an_edit_that_changed_nothing_fails_with_its_reason(self):
        # Proof run 2 (2 Dec 2026): IMG_0012's edit failed ("The model could not plan: sequence.settings: 'fps' must
        # be a whole number"), yet the raw video was saved and exported as done, with IMG_7230's notes.
        import main_window
        data = self.root / "data-nothing"
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        store = vidu_overnight.QueueStore(data)
        store.set_queue([(self.videos[0], "")], self.root / "out-nothing")
        window.vidu.show_chat()
        chat = window.vidu.chat

        def fake_send(words):  # The plan fails: the chat says why, nothing changes.
            chat.messages.append({"who": "vidu", "text": "The model could not plan: 'fps' must be a whole number."})
            return object()
        from agent_runtime import Trace
        earlier = [Trace(id="earlier", goal="polish", outcome="ready", note="An earlier video's notes")]
        exported = []
        runner = vidu_overnight.Runner(window, store, poll_ms=20)
        finished = []
        runner.finished.connect(lambda: finished.append(True))
        with mock.patch.object(chat, "send", side_effect=fake_send), \
                mock.patch.object(window.vidu.traces, "traces", return_value=earlier), \
                mock.patch.object(vidu_overnight, "export_and_check",
                                  side_effect=lambda project, out: exported.append(out) or {"mp4": str(out)}):
            self.assertTrue(runner.start())
            end = time.monotonic() + 30
            while not finished and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertTrue(finished)
        [item] = vidu_overnight.QueueStore(data).items
        self.assertEqual(item["status"], "failed")
        self.assertIn("'fps' must be a whole number", item["error"])
        self.assertNotIn("An earlier video's notes", str(item.get("notes", "")))
        self.assertEqual(exported, [], "nothing is exported for it")

    def test_an_edit_whose_plan_was_not_applied_fails(self):
        # Proof run 4 (2 Dec 2026): one refused step undid IMG_7230's whole plan, but the project had changed
        # outside the plan (its vertical frame), so the raw video was exported as "edited".
        import main_window
        from agent_runtime import Trace
        data = self.root / "data-unapplied"
        window = main_window.MainWindow(data_dir=data, offer_recovery=False)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        store = vidu_overnight.QueueStore(data)
        store.set_queue([(self.videos[0], "")], self.root / "out-unapplied")
        window.vidu.show_chat()
        chat = window.vidu.chat
        traces = [Trace(id="earlier", goal="polish", outcome="ready", note="An earlier video's notes",
                        applied=[0, 1])]

        def fake_send(words):  # A plan is made (a new trace), the frame changes, the plan is refused.
            window.editor.set_timeline_range(0, 500)
            traces.append(Trace(id="this", goal="captions", outcome="ready", note="45 captions made ..."))
            chat.messages.append({"who": "vidu", "text": "Proposal 37 (chapters.make) could not be applied, so "
                                                         "nothing was changed."})
            return object()
        exported = []
        runner = vidu_overnight.Runner(window, store, poll_ms=20)
        finished = []
        runner.finished.connect(lambda: finished.append(True))
        with mock.patch.object(chat, "send", side_effect=fake_send), \
                mock.patch.object(window.vidu.traces, "traces", side_effect=lambda: list(traces)), \
                mock.patch.object(vidu_overnight, "export_and_check",
                                  side_effect=lambda project, out: exported.append(out) or {"mp4": str(out)}):
            self.assertTrue(runner.start())
            end = time.monotonic() + 30
            while not finished and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertTrue(finished)
        [item] = vidu_overnight.QueueStore(data).items
        self.assertEqual(item["status"], "failed")
        self.assertIn("could not be applied", item["error"])
        self.assertEqual(exported, [], "the raw video is never exported as edited")

    def test_an_edit_that_cannot_be_stopped_ends_the_queue(self):
        sent, _cancelled, statuses = self.run_slow_queue(self.root / "data-runs-on", stops=False)
        self.assertEqual([name for name, _busy in sent], ["first talk.mp4"], "never the next video meanwhile")
        self.assertEqual(statuses, ["failed", "waiting"], "the next video waits for the next start")

    def test_the_menu_carries_it(self):
        import ui_command_catalog
        self.assertIn("edit_videos_overnight", ui_command_catalog.UI_COMMANDS)


if __name__ == "__main__":
    unittest.main()
