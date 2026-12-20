"""Vidu's panel Ask row (plan v2 Phase C; decisions P19, Q22): a typed request is first tried as a quick command and
a match runs through the command layer in the host window (one undo, source "quick") after its sentence is shown;
no match shows what was not understood with examples and goes on to the existing path (requested("ask", text));
a refusal is said in plain words; Hold to Talk records only while held, shows the words and runs them the same
way; the microphone note is shown once."""

import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import command_catalog
import command_layer
import vidu_panel
import voice_commands
from media_engine import discover_tools, probe_media
from project import Editor, Project
from tests.test_quick_commands import FakeHost
from tests.test_voice_commands import FakeRecorder

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _wait(app, condition, seconds=30) -> bool:
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class PanelQuickPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-quick-panel-"))
        ffmpeg, _probe = discover_tools()
        cls.talk = cls.folder / "talk.mp4"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=4",
                        "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=4", "-map", "0:v",
                        "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                        str(cls.talk)], check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)
        command_catalog.install_commands()

    def _panel(self, playhead=2000):
        editor = Editor(Project.new("Quick panel"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source = editor.add_source(probe_media(self.talk))
        clip_id = editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=4000)
        host = FakeHost(editor, selected=[clip_id], playhead=playhead)
        host.data_dir = self.folder / f"data-{len(os.listdir(self.folder))}"
        panel = vidu_panel.ViduPanel(host=host)
        self.addCleanup(panel.deleteLater)
        asked = []
        panel.requested.connect(lambda action, argument: asked.append((action, argument)))
        return panel, host, editor, clip_id, asked

    def test_a_typed_request_runs_as_a_quick_command_in_one_undo(self):
        panel, host, editor, _clip_id, asked = self._panel()
        steps = len(editor.history()[0])
        records = []
        listener = lambda record, _before, _after: records.append(record)  # noqa: E731
        command_layer.add_listener(listener)
        self.addCleanup(command_layer.remove_listener, listener)
        panel.ask_edit.setText("split here")
        panel.ask_button.click()
        self.assertEqual(len(editor.project.clips), 2)
        self.assertEqual(len(editor.history()[0]), steps + 1, "one undo step")
        self.assertEqual([(record.id, record.source) for record in records], [("clip.split", "quick")])
        self.assertEqual(panel.answer.text(), "Split the clip at the playhead.")
        self.assertTrue(panel.answer.isVisibleTo(panel))
        self.assertEqual(panel.ask_edit.text(), "", "the box is cleared for the next request")
        self.assertEqual(asked, [], "an understood request never goes to the model")
        self.assertEqual(host.after[-1][1], 1, "the window refreshes after the edit")
        panel.ask("واپس کرو")
        self.assertEqual(len(editor.project.clips), 1)
        self.assertEqual(panel.answer.text(), "Undone: Quick command: Split clip.")

    def test_no_match_shows_examples_and_goes_on_to_the_existing_path(self):
        panel, _host, editor, _clip_id, asked = self._panel()
        panel.ask_edit.setText("make it better")
        panel.ask()
        self.assertEqual(len(editor.project.clips), 1, "nothing was done")
        self.assertIn("Nothing was done", panel.answer.text())
        self.assertIn("Try:", panel.answer.text())
        self.assertEqual(asked, [("ask", "make it better")])
        panel.ask("remove pauses")
        self.assertIn("how many seconds", panel.answer.text())
        self.assertEqual(asked[-1], ("ask", "remove pauses"))
        self.assertFalse(panel.ask(""))

    def test_a_refusal_is_said_in_plain_words_and_nothing_changes(self):
        panel, host, editor, _clip_id, asked = self._panel(playhead=9000)
        host.selected = []
        self.assertFalse(panel.ask("clip hatao"))
        self.assertEqual(len(editor.project.clips), 1)
        self.assertIn("Not done: Select a clip first", panel.answer.text())
        self.assertEqual(asked, [])

    def test_hold_to_talk_records_only_while_held_and_runs_the_words(self):
        panel, host, editor, _clip_id, _asked = self._panel()
        recorder = FakeRecorder(seconds=1.5)
        ready = {"ok": True, "reason": "", "model": Path("fake-model.bin"), "microphone": "Test microphone",
                 "whisper": True}
        with mock.patch.object(voice_commands, "availability", return_value=ready), \
                mock.patch.object(voice_commands, "Recorder", lambda parent=None: recorder), \
                mock.patch.object(voice_commands, "transcribe_pcm", lambda pcm, model, **options: "split here"), \
                mock.patch.object(vidu_panel.QMessageBox, "information") as note:
            # The first hold shows the microphone note once and records nothing.
            panel.talk_button.pressed.emit()
            panel.talk_button.released.emit()
            self.assertEqual(note.call_count, 1)
            self.assertIn("only while you hold", note.call_args[0][2])
            self.assertEqual(recorder.starts, 0)
            self.assertIn("hold the button again", panel.answer.text())
            self.assertTrue(voice_commands.note_shown(host.data_dir))
            # The second hold records between press and release, the words come back and run.
            panel.talk_button.pressed.emit()
            self.assertEqual(note.call_count, 1, "the note is shown once")
            self.assertTrue(recorder.recording)
            self.assertIn("Listening", panel.talk_button.text())
            panel.talk_button.released.emit()
            self.assertFalse(recorder.recording)
            self.assertTrue(_wait(self.app, lambda: len(editor.project.clips) == 2), panel.answer.text())
        self.assertEqual((recorder.starts, recorder.stops), (1, 1))
        self.assertEqual(panel.answer.text(), 'Heard "split here". Split the clip at the playhead.')
        self.assertEqual(panel.talk_button.text(), "Hold to Talk")
        self.assertTrue(panel.ask_button.isEnabled())

    def test_when_this_pc_cannot_the_button_says_why_and_records_nothing(self):
        panel, _host, editor, _clip_id, _asked = self._panel()
        missing = {"ok": False, "reason": "No speech model is installed. Sequence > Transcribe Media Offline "
                   "(Whisper)... downloads one (the Draft model is enough).", "model": None, "microphone": "",
                   "whisper": True}
        with mock.patch.object(voice_commands, "availability", return_value=missing), \
                mock.patch.object(vidu_panel.QMessageBox, "information") as note:
            panel.talk_button.pressed.emit()
            panel.talk_button.released.emit()
        self.assertEqual(note.call_count, 0)
        self.assertIsNone(panel._voice)
        self.assertIn("No speech model", panel.answer.text())
        self.assertIn("No speech model", panel.talk_button.toolTip())
        self.assertEqual(len(editor.project.clips), 1)


if __name__ == "__main__":
    unittest.main()
