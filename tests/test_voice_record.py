"""voice_record: Record Voice-over (the owner's answer R44). Tests never open a microphone: the device part
(MicRecorder) is replaced by a stand-in that hands the dialog PCM. Checked: the take's name and folder, the sample
formats, the WAV written while recording, the count-in, Stop / Record Again / Cancel, the level meter and the "too
loud" warning, no microphone, placing the take in one undo on a Voice-over track, recitation kept clear unless the
owner places it there himself, the window's flow and the registrations.
"""

from __future__ import annotations

from array import array
import math
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest import mock
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox  # noqa: E402

import command_catalog  # noqa: E402
import command_layer  # noqa: E402
import voice_record as vr  # noqa: E402

command_catalog.install_commands()
APP = QApplication.instance() or QApplication([])


def tone(seconds: float, amplitude: int = 2000, rate: int = 48000) -> bytes:
    samples = array("h", (int(amplitude * math.sin(2 * math.pi * 220 * index / rate))
                          for index in range(int(seconds * rate))))
    return samples.tobytes()


class FakeRecorder(QObject):
    """Stands in for the microphone: start() gives (rate, channels); the test emits ``chunk`` itself."""
    chunk = Signal(bytes)
    failed = Signal(str)

    def __init__(self, *, error: str = ""):
        super().__init__()
        self.error = error
        self.recording = False
        self.devices = []

    def start(self, device):
        if self.error:
            raise RuntimeError(self.error)
        self.devices.append(device)
        self.recording = True
        return 48000, 1

    def stop(self):
        self.recording = False


class Temporary(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-voice-record-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def take(self, seconds: float = 1.5, name: str = "take.wav") -> str:
        writer = vr.TakeWriter(self.root / name, 48000, 1)
        writer.write(tone(seconds))
        return str(writer.finish())


class FileTests(Temporary):
    def test_take_names_are_dated_and_never_reused(self):
        when = 1_800_000_000.0
        first = vr.take_path(self.root, when)
        self.assertRegex(first.name, r"^Voice-over take \d{4}-\d\d-\d\d \d\d-\d\d-\d\d\.wav$")
        first.write_bytes(b"x")
        second = vr.take_path(self.root, when)
        self.assertEqual(second.name, first.stem + " (2).wav")
        second.with_name(second.name + ".part").write_bytes(b"x")  # A take being recorded holds its name too.
        self.assertEqual(vr.take_path(self.root, when).name, first.stem + " (3).wav")

    def test_the_folder_is_beside_the_project_like_generated_voices(self):
        self.assertEqual(vr.take_folder(self.root / "talk.cutroom"), self.root / "Cutroom Voice")
        self.assertEqual(vr.take_folder(None, self.root), self.root / "voice")
        with self.assertRaises(ValueError):
            vr.take_folder(None, None)

    def test_every_microphone_format_becomes_16_bit(self):
        self.assertEqual(vr.to_int16(struct.pack("<3h", 1, -2, 3) + b"\x07", "int16"), struct.pack("<3h", 1, -2, 3))
        self.assertEqual(vr.to_int16(struct.pack("<2f", 1.0, -2.0), "float"), struct.pack("<2h", 32767, -32767))
        self.assertEqual(vr.to_int16(struct.pack("<2i", 65536 * 100, -65536), "int32"), struct.pack("<2h", 100, -1))
        self.assertEqual(vr.to_int16(bytes([128, 255, 0]), "uint8"), struct.pack("<3h", 0, 127 * 256, -32768))
        with self.assertRaises(ValueError):
            vr.to_int16(b"", "int24")

    def test_the_take_is_written_while_recording_and_renamed_at_the_end(self):
        writer = vr.TakeWriter(self.root / "a.wav", 48000, 1)
        writer.write(tone(0.5))
        writer.write(tone(0.25) + b"\x01")  # Half a sample waits for nothing: it is dropped.
        self.assertTrue((self.root / "a.wav.part").is_file())
        self.assertFalse((self.root / "a.wav").exists())
        self.assertAlmostEqual(writer.seconds, 0.75)
        path = writer.finish()
        self.assertFalse((self.root / "a.wav.part").exists())
        with wave.open(str(path), "rb") as handle:
            self.assertEqual((handle.getnchannels(), handle.getsampwidth(), handle.getframerate(),
                              handle.getnframes()), (1, 2, 48000, 36000))
        self.assertEqual(vr.take_length_ms(path), 750)
        other = vr.TakeWriter(self.root / "b.wav", 48000, 1)
        other.write(tone(0.1))
        other.discard()
        self.assertEqual(sorted(item.name for item in self.root.iterdir()), ["a.wav"])

    def test_a_missing_or_empty_take_is_a_plain_error(self):
        with self.assertRaisesRegex(ValueError, "could not be read"):
            vr.take_length_ms(self.root / "none.wav")
        empty = vr.TakeWriter(self.root / "empty.wav", 48000, 1).finish()
        with self.assertRaisesRegex(ValueError, "empty"):
            vr.take_length_ms(empty)


class CommandTests(Temporary):
    def editor(self):
        from command_fixtures import basic
        return basic()

    def test_the_take_is_placed_on_a_voice_over_track_in_one_undo(self):
        from project import clone_data
        editor, _refs = self.editor()
        before = clone_data(editor.project)
        path = self.take(1.5)
        result = command_layer.run(editor, "audio.place_recorded_voice", {"path": path, "start_ms": 70000})
        project = editor.project
        clip = project.clip(result["clip_id"])
        source = project.source(result["source_id"])
        track = next(item for item in project.tracks if item.id == result["track_id"])
        self.assertEqual((clip.start_ms, clip.in_ms, clip.duration_ms), (70000, 0, 1500))
        self.assertEqual((track.name, track.kind), ("Voice-over", "Audio"))
        self.assertEqual((source.media_type, source.has_audio, source.has_video, source.sound_type),
                         ("Audio", True, False, "dialogue"))
        self.assertEqual(Path(source.path), Path(path).resolve())
        self.assertEqual((result["seconds"], result["over_recitation"]), (1.5, False))
        self.assertEqual(editor.command_history[-1].id, "audio.place_recorded_voice")
        editor.undo()
        self.assertEqual(editor.project, before)

    def test_a_second_take_shares_the_source_and_finds_a_free_track(self):
        editor, _refs = self.editor()
        path = self.take(2.0)
        first = editor.place_recorded_voice(path, 70000)
        overlapping = editor.place_recorded_voice(path, 71000)
        later = editor.place_recorded_voice(path, 80000)
        self.assertEqual(first["source_id"], overlapping["source_id"])
        names = {item.id: item.name for item in editor.project.tracks}
        self.assertEqual((names[first["track_id"]], names[overlapping["track_id"]]), ("Voice-over", "Voice-over 2"))
        self.assertEqual(later["track_id"], first["track_id"])

    def test_recitation_is_kept_clear_unless_the_owner_places_it_there(self):
        from broll import protected_spans
        from project import clone_data
        editor, refs = self.editor()
        editor.set_source_protected_ranges(refs["talk"], [[0, 60000]])
        self.assertTrue(protected_spans(editor.project))
        path = self.take(1.0)
        before = clone_data(editor.project)
        with self.assertRaisesRegex(ValueError, "protected recitation at 0:00"):
            editor.place_recorded_voice(path, 0)
        self.assertEqual(editor.project, before)
        self.assertTrue(vr.recitation_overlap(editor.project, 0, 1000))
        result = editor.place_recorded_voice(path, 0, over_recitation=True)
        self.assertTrue(result["over_recitation"])
        self.assertEqual(editor.project.clip(result["clip_id"]).start_ms, 0)

    def test_bad_requests_change_nothing(self):
        from project import clone_data
        editor, _refs = self.editor()
        before = clone_data(editor.project)
        path = self.take(1.0)
        for arguments in ({"path": str(self.root / "voice.mp3")}, {"path": str(self.root / "gone.wav")},
                          {"path": path, "start_ms": -5}):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                editor.place_recorded_voice(**arguments)
        self.assertEqual(editor.project, before)


class DialogTests(Temporary):
    def dialog(self, recorder=None, microphones=(("Test microphone", "device-1"),), count_in=3):
        dialog = vr.RecordVoiceDialog(None, folder=self.root / "Cutroom Voice", microphones_found=list(microphones),
                                      recorder=recorder or FakeRecorder(), count_in=count_in)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_no_microphone_says_so_and_records_nothing(self):
        dialog = self.dialog(microphones=())
        self.assertEqual(dialog.status.text(), "No microphone found. Plug one in and try again.")
        self.assertFalse(dialog.record_button.isEnabled())
        self.assertFalse(dialog.record())
        self.assertFalse(dialog.place_button.isEnabled())

    def test_count_in_record_meter_and_stop(self):
        recorder = FakeRecorder()
        dialog = self.dialog(recorder)
        self.assertTrue(dialog.record())
        self.assertEqual((dialog.state, dialog.status.text()), ("counting", "3"))
        self.assertFalse(recorder.recording, "Nothing is recorded during the count-in")
        dialog._tick()
        self.assertEqual(dialog.status.text(), "2")
        dialog._tick()
        dialog._tick()
        self.assertEqual((dialog.state, recorder.devices), ("recording", ["device-1"]))
        recorder.chunk.emit(tone(1.0, amplitude=3000))
        self.assertGreater(dialog.meter.current[0], -30.0)
        self.assertNotEqual(dialog.warning.text(), vr.TOO_LOUD, "A normal voice is not too loud")
        recorder.chunk.emit(tone(0.5, amplitude=32000))
        self.assertEqual(dialog.warning.text(), vr.TOO_LOUD)
        self.assertEqual(dialog.status.text(), "Recording 0:01")
        self.assertTrue(dialog.stop())
        self.assertEqual(dialog.state, "done")
        self.assertFalse(recorder.recording)
        self.assertTrue(dialog.place_button.isEnabled())
        self.assertEqual(vr.take_length_ms(dialog.values()["path"]), 1500)
        self.assertEqual(Path(dialog.values()["path"]).parent, self.root / "Cutroom Voice")
        self.assertEqual(dialog.status.text(), "Take ready: 0:01")

    def test_stop_during_the_count_in_records_nothing(self):
        recorder = FakeRecorder()
        dialog = self.dialog(recorder)
        dialog.record()
        self.assertFalse(dialog.stop())
        self.assertEqual(dialog.state, "idle")
        self.assertEqual(recorder.devices, [])

    def test_record_again_throws_the_old_take_away(self):
        recorder = FakeRecorder()
        dialog = self.dialog(recorder, count_in=0)
        dialog.record()
        recorder.chunk.emit(tone(1.0))
        dialog.stop()
        old = Path(dialog.values()["path"])
        self.assertTrue(old.is_file())
        self.assertTrue(dialog.record_again())
        self.assertFalse(old.exists())
        self.assertEqual((dialog.state, dialog.values()["path"]), ("recording", ""))

    def test_a_too_short_take_is_not_kept(self):
        recorder = FakeRecorder()
        dialog = self.dialog(recorder, count_in=0)
        dialog.record()
        recorder.chunk.emit(tone(0.1))
        self.assertFalse(dialog.stop())
        self.assertEqual(dialog.state, "idle")
        self.assertIn("too short", dialog.warning.text())
        self.assertEqual(list((self.root / "Cutroom Voice").iterdir()), [])

    def test_cancel_while_recording_keeps_nothing(self):
        recorder = FakeRecorder()
        dialog = self.dialog(recorder, count_in=0)
        dialog.record()
        recorder.chunk.emit(tone(0.5))
        dialog.reject()
        self.assertFalse(recorder.recording)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(list((self.root / "Cutroom Voice").iterdir()), [])

    def test_cancel_asks_before_throwing_a_long_take_away(self):
        recorder = FakeRecorder()
        dialog = self.dialog(recorder, count_in=0)
        dialog.record()
        recorder.chunk.emit(tone(vr.ASK_SECONDS + 1))
        dialog.stop()
        path = Path(dialog.values()["path"])
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            dialog.reject()
        asked.assert_called_once()
        self.assertTrue(path.is_file(), "No: the take stays")
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            dialog.reject()
        self.assertFalse(path.exists())

    def test_the_real_recorder_without_a_device_never_opens_anything(self):
        recorder = vr.MicRecorder()
        self.addCleanup(recorder.deleteLater)
        with self.assertRaisesRegex(RuntimeError, "No microphone found"):
            recorder.start(None)
        self.assertFalse(recorder.recording)
        recorder.stop()  # Stopping a recorder that never started is harmless.
        for name, device in vr.microphones():  # Only listed here, never opened.
            self.assertTrue(name)
            self.assertFalse(device.isNull())

    def test_a_microphone_that_cannot_open_is_said_plainly(self):
        dialog = self.dialog(FakeRecorder(error="The microphone could not be opened."), count_in=0)
        self.assertFalse(dialog.record())
        self.assertEqual(dialog.state, "idle")
        self.assertEqual(dialog.warning.text(), "The microphone could not be opened.")

    def test_a_microphone_that_stops_midway_keeps_nothing(self):
        recorder = FakeRecorder()
        dialog = self.dialog(recorder, count_in=0)
        dialog.record()
        recorder.chunk.emit(tone(0.5))
        recorder.failed.emit("The microphone stopped.")
        self.assertEqual(dialog.state, "idle")
        self.assertEqual(dialog.warning.text(), "The microphone stopped.")
        self.assertEqual(list((self.root / "Cutroom Voice").iterdir()), [])


class FakeDialog:
    def __init__(self, path):
        self.path = path

    def exec(self):
        return QDialog.DialogCode.Accepted if self.path else QDialog.DialogCode.Rejected

    def values(self):
        return {"path": self.path}


class FakeWindow:
    def __init__(self, editor, root, playhead=0):
        self.editor = editor
        self.project_path = root / "talk.cutroom"
        self.data_dir = root
        self._playhead_ms = playhead
        self.errors, self.messages, self.paused = [], [], 0
        bar = mock.Mock()
        bar.showMessage.side_effect = self.messages.append
        self.statusBar = lambda: bar

    def pause_playback(self):
        self.paused += 1

    def _error(self, title, message):
        self.errors.append((title, message))

    def _edit(self, operation):
        try:
            operation()
        except ValueError as error:
            self._error("Edit could not be applied", str(error))
            return False
        return True


class WindowTests(Temporary):
    def window(self, playhead=70000):
        from command_fixtures import basic
        editor, refs = basic()
        return FakeWindow(editor, self.root, playhead), refs

    def test_no_microphone_is_a_plain_message(self):
        window, _refs = self.window()
        with mock.patch.object(vr, "microphones", return_value=[]):
            self.assertFalse(vr.run_from_window(window))
        self.assertEqual(window.errors, [("Record Voice-over", "No microphone found. Plug one in and try again.")])

    def test_the_take_goes_at_the_playhead(self):
        window, _refs = self.window(70000)
        path = self.take(1.0)
        folders = []

        def factory(_parent, folder):
            folders.append(folder)
            return FakeDialog(path)
        self.assertTrue(vr.run_from_window(window, dialog_factory=factory))
        self.assertEqual(folders, [self.root / "Cutroom Voice"])
        self.assertEqual(window.paused, 1, "Playback is paused: the speakers would be heard in the take")
        clip = window.editor.project.clips[-1]
        self.assertEqual((clip.start_ms, clip.duration_ms), (70000, 1000))
        self.assertIn("one undo", window.messages[-1])

    def test_cancel_places_nothing(self):
        window, _refs = self.window()
        count = len(window.editor.project.clips)
        self.assertFalse(vr.run_from_window(window, dialog_factory=lambda *_: FakeDialog("")))
        self.assertEqual(len(window.editor.project.clips), count)

    def test_over_recitation_the_owner_is_asked_first(self):
        window, refs = self.window(0)
        window.editor.set_source_protected_ranges(refs["talk"], [[0, 60000]])
        path = self.take(1.0)
        count = len(window.editor.project.clips)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            self.assertFalse(vr.run_from_window(window, dialog_factory=lambda *_: FakeDialog(path)))
        self.assertIn("protected recitation", asked.call_args.args[2])
        self.assertEqual(len(window.editor.project.clips), count)
        self.assertIn("kept in", window.messages[-1])
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(vr.run_from_window(window, dialog_factory=lambda *_: FakeDialog(path)))
        self.assertEqual(window.editor.project.clips[-1].start_ms, 0)


class RegistrationTests(unittest.TestCase):
    def test_owner_only_catalogued_and_in_the_menu_list(self):
        import auto_plan
        from ui_command_catalog import UI_COMMANDS
        spec = command_layer.get("audio.place_recorded_voice")
        self.assertEqual(spec.method, "place_recorded_voice")
        self.assertIn("audio.place_recorded_voice", auto_plan.NOT_FOR_MODELS)
        self.assertIn("record_voice_over", UI_COMMANDS)
        self.assertEqual({param.name for param in spec.params}, {"path", "start_ms", "over_recitation"})

    def test_the_menu_sits_beside_generate_voice_over(self):
        source = Path(__file__).resolve().parents[1].joinpath("main_window.py").read_text(encoding="utf-8")
        generate = source.index('"Generate Voice-over...", self.generate_voice_over')
        record = source.index('"Record Voice-over...", self.record_voice_over')
        self.assertLess(0, record - generate)
        self.assertLess(record - generate, 200)


if __name__ == "__main__":
    unittest.main()
