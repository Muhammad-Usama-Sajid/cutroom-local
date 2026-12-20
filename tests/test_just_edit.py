"""Just Edit, the start screen (request 133, PLAN_FINISHED_PRODUCT.md stage 5): drop videos, get them back edited -
the queue, the rows, Do It Again, his mark, and the main window's start. Generated files only."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

import just_edit
import vidu_overnight


def setUpModule():
    global APP
    APP = QApplication.instance() or QApplication([])


class JustEditTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.video = self.root / "IMG_1.MOV"
        self.video.write_bytes(b"v")
        (self.root / "notes.txt").write_text("x", encoding="utf-8")
        self.store = vidu_overnight.QueueStore(self.root / "data")
        self.started, self.opened, self.shown = [], [], []
        out = mock.patch.object(vidu_overnight, "out_folder", return_value=self.root / "Cutroom Out")
        out.start()
        self.addCleanup(out.stop)
        self.page = just_edit.JustEditWindow(self.store, start=lambda: self.started.append(1) or True,
                                             open_project=self.opened.append, show_editor=lambda: self.shown.append(1))
        self.addCleanup(self.page.deleteLater)

    def test_only_videos_are_taken_from_a_drop(self):
        paths = just_edit.video_paths([QUrl.fromLocalFile(str(self.video)),
                                       QUrl.fromLocalFile(str(self.root / "notes.txt")),
                                       QUrl.fromLocalFile(str(self.root / "gone.mp4"))])
        self.assertEqual(paths, [str(self.video)])

    def test_dropped_videos_are_queued_with_no_words_and_the_queue_starts(self):
        self.assertTrue(self.page.empty.isVisibleTo(self.page))
        self.page.drop.dropped.emit([str(self.video)])
        [item] = vidu_overnight.QueueStore(self.root / "data").items
        self.assertEqual((item["file"], item["words"], item["output"]),
                         (str(self.video), "", str(self.root / "Cutroom Out")))
        self.assertEqual(self.started, [1])
        self.assertEqual(self.page.list.count(), 1)
        self.assertFalse(self.page.empty.isVisibleTo(self.page))
        self.assertEqual(vidu_overnight.words_for(item["words"]), vidu_overnight.STANDING_ORDER)

    def test_a_wish_goes_with_the_next_videos_only(self):
        self.page.wish.setText("  no   music ")
        self.page.add_videos([str(self.video)])
        self.page.add_videos([str(self.video)])
        self.assertEqual([item["words"] for item in self.store.items], ["no music", ""])

    def test_a_finished_video_has_its_buttons_mark_and_do_it_again(self):
        [item] = self.page.add_videos([str(self.video)])
        mp4 = self.root / "Cutroom Out" / "IMG_1 - Vidu.mp4"
        self.store.update(item["id"], status="done", mp4=str(mp4), project=str(self.root / "p.cutroom"),
                          started="2026-12-01 10:00:00", ended="2026-12-01 10:09:00")
        self.page.refresh()
        row = self.page.row(item["id"])
        self.assertEqual(set(row.buttons), {"play", "folder", "again", "editor"})
        self.assertIn("Finished in 9 minutes", row.status.text())
        row.mark.setCurrentIndex(8)
        self.assertEqual(vidu_overnight.QueueStore(self.root / "data").items[0]["mark"], 8)
        self.page.row_action(item["id"], "editor")
        self.assertEqual(self.opened, [str(self.root / "p.cutroom")])
        again = self.page.again(item["id"], "less text on screen")
        self.assertEqual((again["file"], again["words"]), (str(self.video), "less text on screen"))
        self.assertEqual(len(self.started), 2)

    def test_a_waiting_video_has_no_buttons_and_a_failed_one_can_be_tried_again(self):
        [item] = self.page.add_videos([str(self.video)])
        self.assertEqual(self.page.row(item["id"]).buttons, {})
        self.store.update(item["id"], status="failed", error="the export failed")
        self.page.refresh()
        row = self.page.row(item["id"])
        self.assertEqual(set(row.buttons), {"again"})
        self.assertIn("Not finished: the export failed", row.status.text())


class WindowTests(unittest.TestCase):
    def test_the_window_shows_it_and_starts_the_queue_only_when_free(self):
        import main_window
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            window = main_window.MainWindow(data_dir=root / "data", offer_recovery=False)
            self.addCleanup(window.close)
            started = []
            with mock.patch.object(vidu_overnight, "out_folder", return_value=root / "out"), \
                    mock.patch.object(vidu_overnight.Runner, "start", lambda runner: started.append(runner) or True):
                window.show_just_edit()
                page = window._just_edit
                self.assertTrue(page.isVisible())
                self.assertFalse(window.start_queue(), "nothing to edit")
                video = root / "talk.mp4"
                video.write_bytes(b"v")
                with mock.patch.object(type(window.editor), "dirty", new_callable=mock.PropertyMock,
                                       return_value=True):
                    page.add_videos([str(video)])
                self.assertEqual(started, [], "unsaved changes: it waits")
                page.add_videos([str(video)])
                self.assertEqual(len(started), 1)
            page.close()
            import ui_command_catalog
            self.assertIn("just_edit_drop_videos", ui_command_catalog.UI_COMMANDS)


if __name__ == "__main__":
    unittest.main()
