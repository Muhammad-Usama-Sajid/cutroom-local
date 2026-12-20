"""The command journal in the window (main_window.py with command_journal.py; plan v2 Phase C "Write-ahead
command journal", decision 37): the start-up offer "Replay N commands since your last save (until HH:MM)" with a
stubbed journal left by a crash - Replay rebuilds the project as ONE undo step on top of the saved file; a newer
recovery snapshot wins; a journal the owner let go (saved or discarded after it) is not offered; a save truncates
the journal and an open starts a new base. No network."""

import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from command_journal import CommandJournal, read
from project import Editor, Project, Source, new_id
from project_store import RecoveryStore, load_project, save_project


class Answer:
    """QMessageBox.exec stand-in: records each question and clicks the button named ``choose``."""

    def __init__(self, choose):
        self.choose, self.asked = choose, []

        def run(box):
            self.asked.append((box.windowTitle(), box.text(), [button.text() for button in box.buttons()]))
            button = next(button for button in box.buttons() if button.text().replace("&", "") == self.choose)
            button.click()
            return 0
        self.exec = run


class JournalWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Removed last, after the window's own cleanup closed its log (a cleanup runs after tearDown would).
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-journal-window-", ignore_cleanup_errors=True)
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.data_dir = self.root / "appdata"
        self.media = self.root / "talk.mp4"
        self.media.write_bytes(b"not really a video")
        self.file = self.root / "talk.cutroom.json"
        project = Project.new("Talk")
        project.sources.append(Source(new_id(), str(self.media), "talk.mp4", "Video", 6500, True, True, 1920, 1080,
                                      30.0))
        save_project(project, self.file)
        self.project_id = project.id

    def _crashed_journal(self):
        """A journal as a crash leaves it: three commands after the open, never saved. Returns the editor."""
        journal = CommandJournal(self.data_dir)
        editor = Editor(load_project(self.file))
        journal.watch(editor)
        journal.start(editor, self.file)
        source = editor.project.sources[0].id
        clip = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        editor.split_clip(clip, 2000)
        editor.add_marker(1000, "Here")
        self.assertTrue(journal.flush())
        journal.stop()
        return editor

    def _window(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.data_dir, offer_recovery=False)
        window._error = mock.Mock()
        self.addCleanup(self._close, window)
        return window

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def test_the_start_up_offer_replays_the_commands_as_one_undo_on_the_saved_file(self):
        expected = self._crashed_journal()
        window = self._window()
        answer = Answer("Replay")
        with mock.patch.object(QMessageBox, "exec", answer.exec), \
                mock.patch.object(QMessageBox, "question", side_effect=AssertionError("the snapshot question")):
            window._offer_recovery()
        window._error.assert_not_called()
        self.assertEqual(len(answer.asked), 1)
        title, text, buttons = answer.asked[0]
        self.assertEqual(title, "Recover Project")
        self.assertIn("The command journal holds 3 commands since your last save of 'talk.cutroom.json' (until ", text)
        self.assertIn("Replay them? The result is one undo step", text)
        self.assertEqual(sorted(label.replace("&", "") for label in buttons), ["Not now", "Replay"])
        self.assertEqual(window.editor.project.to_dict(), expected.project.to_dict(), "Byte-identical, ids and all")
        self.assertEqual(window.project_path, self.file.resolve())
        self.assertTrue(window.editor.dirty, "Nothing is written until the owner saves")
        labels, current = window.editor.history()
        self.assertEqual((labels[-1], current), ("Replay 3 commands", 1))
        self.assertTrue(window.statusBar().currentMessage().startswith("Replay 3 commands (until "))
        self.assertEqual(window.last_save_label.text(), "Replayed 3 - unsaved")
        self.assertTrue(window.command_journal.flush())
        contents = read(window.command_journal.path)
        self.assertEqual(contents.base.file, str(self.file.resolve()))
        self.assertEqual([entry.command for entry in contents.entries], ["clip.add", "clip.split", "marker.add"])
        self.assertEqual({entry.group for entry in contents.entries}, {"Replay 3 commands"})
        self.assertEqual([entry.group_new for entry in contents.entries], [True, False, False])
        # One Undo takes the whole block back; the journal records that undo, so a replay of it agrees.
        window.editor.undo()
        self.assertEqual(window.editor.project.to_dict(), load_project(self.file).to_dict())
        self.assertTrue(window.command_journal.flush())
        self.assertEqual(read(window.command_journal.path).entries[-1].command, "history.undo")

    def test_a_newer_recovery_snapshot_wins_and_an_acknowledged_journal_is_not_offered(self):
        expected = self._crashed_journal()
        time.sleep(0.05)
        RecoveryStore(self.data_dir / "recovery").snapshot(expected.project, str(self.file))
        window = self._window()
        with mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no replay box")), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as question:
            window._offer_recovery()
        question.assert_called_once()
        self.assertIn("recovery snapshot is available for Talk", question.call_args[0][2])
        self.assertEqual(len(window.editor.project.clips), 0, "Nothing replayed, nothing restored")
        # The owner saved or discarded after the journal: neither is offered.
        window._acknowledged[self.project_id] = time.time() + 1
        with mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no replay box")), \
                mock.patch.object(QMessageBox, "question", side_effect=AssertionError("no snapshot question")):
            window._offer_recovery()

    def test_the_offer_with_an_older_snapshot_has_a_restore_button_and_not_now_changes_nothing(self):
        RecoveryStore(self.data_dir / "recovery").snapshot(load_project(self.file), str(self.file))
        time.sleep(0.05)
        self._crashed_journal()
        window = self._window()
        answer = Answer("Not now")
        with mock.patch.object(QMessageBox, "exec", answer.exec):
            window._offer_recovery()
        self.assertEqual(sorted(label.replace("&", "") for label in answer.asked[0][2]),
                         ["Not now", "Replay", "Restore snapshot"])
        self.assertEqual(len(window.editor.project.clips), 0)
        self.assertIsNone(window.project_path)
        self.assertEqual(len(window.command_journal.pending()), 1, "Not now keeps the journal")

    def test_a_save_truncates_the_journal_and_an_open_starts_a_new_base(self):
        window = self._window()
        window._open_project_path(str(self.file))
        self.assertTrue(window.command_journal.flush())
        contents = read(window.command_journal.path)
        self.assertEqual((contents.base.file, contents.entries), (str(self.file.resolve()), []))
        window.editor.add_marker(500, "One")
        self.assertTrue(window.command_journal.flush())
        self.assertEqual([entry.command for entry in read(window.command_journal.path).entries], ["marker.add"])
        self.assertEqual(window.command_journal.pending(exclude=())[0].count, 1)
        self.assertTrue(window.save())
        self.assertTrue(window.command_journal.flush())
        contents = read(window.command_journal.path)
        self.assertEqual(contents.entries, [])
        self.assertEqual((contents.base.size, contents.base.mtime_ns),
                         (self.file.stat().st_size, self.file.stat().st_mtime_ns))
        self.assertEqual(window.command_journal.pending(exclude=()), [])
        with mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no question")), \
                mock.patch.object(QMessageBox, "question", side_effect=AssertionError("no question")):
            window._offer_recovery()


if __name__ == "__main__":
    unittest.main()
