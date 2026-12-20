"""Room tone in the window (Phase E wave 3 batch Q, the integration of commit f33029c): Find Pauses' review and
Speed Up Quiet Parts offer "Fill cut pauses with room tone" (ticked by default for talks); ticked, the joins get
a faded room-tone clip on the Room tone track in ONE undo with the cut or the speed-up; unticked, the old path runs
unchanged and the learnt WAV is deleted again; Editing Tools > Reduce Echo (De-reverb)... opens the Sound panel's
flow for the selected clip. The room tone is learnt by the find job (time_stretch_dialog.pauses_and_room_tone);
here the learning and the probe are patched (test_room_tone learns a real one). No network."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog

import command_catalog
import media_engine as engine
import pause_cleanup
import time_stretch
import time_stretch_dialog
from command_fixtures import basic
from pause_cleanup import ROOM_TONE_OPTION, ROOM_TONE_TRACK
from project import Source
from speech_map import Pauses

command_catalog.install_commands()

PAUSES = Pauses([(1000, 1500), (6000, 6400)], ["Quiet for 0.5 s.", "Quiet for 0.4 s."], "speech map")


def menu_texts(menu_bar) -> list[str]:
    texts = []

    def walk(menu):
        for action in menu.actions():
            if action.menu():
                walk(action.menu())
            elif not action.isSeparator():
                texts.append(action.text())
    for top in menu_bar.actions():
        if top.menu():
            walk(top.menu())
    return texts


class PausesAndRoomToneTests(unittest.TestCase):
    """The find job: the pauses, then the room tone learnt, or the plain reason none could be."""

    def setUp(self):
        self.editor, self.refs = basic()
        self.directory = tempfile.TemporaryDirectory(prefix="cutroom-room-window-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_learns_after_finding_pauses_and_says_why_when_it_cannot(self):
        wav = self.root / "talk room tone.wav"
        wav.write_bytes(b"RIFF")
        room = Source("tone", str(wav), wav.name, "Audio", 20000, False, True)
        calls = []

        def learn(project, clip_id, folder=None, **kwargs):
            calls.append((clip_id, kwargs["fallback_folder"]))
            return wav
        with mock.patch.object(pause_cleanup, "find_pauses", lambda *a, **k: PAUSES), \
                mock.patch.object(pause_cleanup, "learn_room_tone", learn), \
                mock.patch.object(engine, "probe_media", lambda path: room):
            ranges, found = time_stretch_dialog.pauses_and_room_tone(self.editor.project, self.refs["v1a"],
                                                                     self.root / "fallback")
        self.assertIs(ranges, PAUSES)
        self.assertIs(found, room)
        self.assertEqual(calls, [(self.refs["v1a"], self.root / "fallback")])

        def refuse(*args, **kwargs):
            raise ValueError(pause_cleanup.SILENT_ROOM)
        with mock.patch.object(pause_cleanup, "find_pauses", lambda *a, **k: PAUSES), \
                mock.patch.object(pause_cleanup, "learn_room_tone", refuse):
            _ranges, reason = time_stretch_dialog.pauses_and_room_tone(self.editor.project, self.refs["v1a"], None)
        self.assertEqual(reason, pause_cleanup.SILENT_ROOM, "No room tone: the plain reason, the cut still works")

        def cancelled(*args, **kwargs):
            raise engine.RenderCancelled("Render cancelled.")
        with mock.patch.object(pause_cleanup, "find_pauses", lambda *a, **k: PAUSES), \
                mock.patch.object(pause_cleanup, "learn_room_tone", cancelled):
            with self.assertRaises(engine.RenderCancelled, msg="A cancel stops the whole job"):
                time_stretch_dialog.pauses_and_room_tone(self.editor.project, self.refs["v1a"], None)

        empty = Pauses([], [], "speech map")
        with mock.patch.object(pause_cleanup, "find_pauses", lambda *a, **k: empty), \
                mock.patch.object(pause_cleanup, "learn_room_tone", refuse):
            ranges, found = time_stretch_dialog.pauses_and_room_tone(self.editor.project, self.refs["v1a"], None)
        self.assertEqual((list(ranges), found), ([], ""), "No pauses: nothing is learnt")


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main_window
        cls.app = QApplication.instance() or QApplication([])
        # The window's log file may still be open at cleanup (its handler closes with the window's garbage).
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-room-window-", ignore_cleanup_errors=True)
        cls.root = Path(cls.directory.name)
        cls.window = main_window.MainWindow(data_dir=cls.root / "app", offer_recovery=False)

    @classmethod
    def tearDownClass(cls):
        window = cls.window
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        cls.app.processEvents()
        cls.directory.cleanup()

    def setUp(self):
        window = self.window
        self.editor, self.refs = basic()
        window.editor = self.editor
        clip_id = self.refs["v1a"]
        window._selected_clip = lambda: window.editor.project.clip(clip_id)
        window._start_job = lambda work, done, label, kind: done(work(None, None))
        self.wav = self.root / f"room tone {self._testMethodName}.wav"
        self.wav.write_bytes(b"RIFF")
        self.room = Source("tone", str(self.wav), self.wav.name, "Audio", 20000, False, True)
        self.learnt = []

        def learn(project, clip_id, folder=None, **kwargs):
            self.learnt.append(clip_id)
            return self.wav
        for target, name, value in ((pause_cleanup, "find_pauses", lambda *a, **k: PAUSES),
                                    (pause_cleanup, "learn_room_tone", learn),
                                    (engine, "probe_media", lambda path: self.room)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        original_exec = QDialog.exec
        self.addCleanup(setattr, QDialog, "exec", original_exec)

    def tone_clips(self):
        project = self.window.editor.project
        tracks = {track.id for track in project.tracks if track.name.startswith(ROOM_TONE_TRACK)}
        return sorted((clip for clip in project.clips if clip.track_id in tracks), key=lambda clip: clip.start_ms)

    # ----- Find Pauses
    def test_the_tick_is_on_for_talks_off_for_music_and_greyed_without_room_tone(self):
        window, seen = self.window, {}

        def look(dialog):
            box = window._pause_room_tone
            seen[len(seen)] = (box.text(), box.isChecked(), box.isEnabled(), box.toolTip())
            return QDialog.DialogCode.Rejected
        QDialog.exec = look
        window.find_pauses_dialog()
        self.assertEqual(seen[0][:3], (ROOM_TONE_OPTION, True, True), "A talk: ticked")
        self.assertIn("Nothing was changed", window.statusBar().currentMessage())
        self.assertFalse(self.wav.exists(), "Cancel: the learnt WAV is deleted again")
        self.editor.set_source_sound_type([self.refs["talk"]], "music")
        self.wav.write_bytes(b"RIFF")
        window.find_pauses_dialog()
        self.assertEqual(seen[1][1:3], (False, True), "Music: not ticked, but it can be")
        window._review_pauses(PAUSES, window.editor.revision, clip_id=self.refs["v1a"],
                              room=pause_cleanup.SILENT_ROOM)
        self.assertEqual(seen[2][1:], (False, False, pause_cleanup.SILENT_ROOM), "No room tone: greyed, says why")

    def test_ticked_removes_the_pauses_and_fills_the_joins_in_one_undo(self):
        window = self.window
        QDialog.exec = lambda dialog: QDialog.DialogCode.Accepted
        depth = len(window.editor._undo)
        window.find_pauses_dialog()
        self.assertEqual(self.learnt, [self.refs["v1a"]], "The find job learns the room tone")
        self.assertEqual(window.editor.project.duration_ms, 20000 - 900)
        self.assertEqual(len(window.editor._undo), depth + 1, "The cut and the room tone: one undo")
        tones = self.tone_clips()
        # The joins after removing 1000-1500 and 6000-6400 are at 1000 and 5500.
        self.assertEqual([(clip.start_ms, clip.end_ms) for clip in tones], [(960, 1040), (5460, 5540)])
        self.assertTrue(all(window.editor.project.source(clip.source_id).sound_type == "ambience" for clip in tones))
        message = window.statusBar().currentMessage()
        self.assertIn("Removed 2 pauses (0.9 s).", message)
        self.assertIn("Room tone fills the joins (2 short clips", message)
        self.assertIn("One undo", message)
        self.assertTrue(self.wav.exists(), "The used room tone stays")
        window.editor.undo()
        self.assertEqual(window.editor.project.duration_ms, 20000)
        self.assertEqual(self.tone_clips(), [])

    def test_unticked_keeps_the_old_path(self):
        window = self.window
        calls = []
        original = window.editor.remove_pauses

        def spy(*args, **kwargs):
            calls.append(kwargs)
            return original(*args, **kwargs)
        window.editor.remove_pauses = spy

        def untick(dialog):
            window._pause_room_tone.setChecked(False)
            return QDialog.DialogCode.Accepted
        QDialog.exec = untick
        depth = len(window.editor._undo)
        window.find_pauses_dialog()
        self.assertEqual(calls, [], "Unticked: extract_ranges as before")
        self.assertEqual(window.editor.project.duration_ms, 20000 - 900)
        self.assertEqual(len(window.editor._undo), depth + 1)
        self.assertEqual(self.tone_clips(), [])
        self.assertFalse(any(track.name == ROOM_TONE_TRACK for track in window.editor.project.tracks))
        self.assertEqual(window.statusBar().currentMessage(), "Removed 2 pauses (0.9 s). One undo restores them.")
        self.assertFalse(self.wav.exists(), "The unused room tone is deleted")

    # ----- Speed Up Quiet Parts
    def test_speed_up_fills_the_joins_in_the_same_undo(self):
        window = self.window
        saved_env = os.environ.pop(time_stretch.SOUND_ENV, None)
        self.addCleanup(lambda: os.environ.__setitem__(time_stretch.SOUND_ENV, saved_env) if saved_env is not None
                        else os.environ.pop(time_stretch.SOUND_ENV, None))

        def accept(dialog):
            _dialog, listing, _spin, _combo = window._quiet_parts_dialog
            self.assertTrue(window._quiet_parts_room_tone.isChecked(), "A talk: ticked by default")
            listing.item(1).setCheckState(Qt.CheckState.Unchecked)
            return QDialog.DialogCode.Accepted
        QDialog.exec = accept
        depth = len(window.editor._undo)
        window.speed_up_quiet_parts_dialog()
        self.assertEqual(window.editor.project.duration_ms, 20000 - 375, "1000-1500 at 4x")
        self.assertEqual(len(window.editor._undo), depth + 1, "The speed-up and the room tone: one undo")
        tones = self.tone_clips()
        self.assertEqual([(clip.start_ms, clip.end_ms) for clip in tones], [(960, 1040), (1085, 1165)],
                         "Both edges of the sped part")
        message = window.statusBar().currentMessage()
        self.assertIn("Sped up 1 pauses 4x", message)
        self.assertIn("Room tone fills 2 joins", message)
        window.editor.undo()
        self.assertEqual(window.editor.project.duration_ms, 20000)
        self.assertEqual(self.tone_clips(), [])

    def test_speed_up_unticked_changes_only_the_speed(self):
        window = self.window
        saved_env = os.environ.pop(time_stretch.SOUND_ENV, None)
        self.addCleanup(lambda: os.environ.__setitem__(time_stretch.SOUND_ENV, saved_env) if saved_env is not None
                        else os.environ.pop(time_stretch.SOUND_ENV, None))

        def untick(dialog):
            window._quiet_parts_room_tone.setChecked(False)
            return QDialog.DialogCode.Accepted
        QDialog.exec = untick
        window.speed_up_quiet_parts_dialog()
        self.assertEqual(window.editor.project.duration_ms, 20000 - 375 - 300)
        self.assertEqual(self.tone_clips(), [])
        self.assertNotIn("Room tone", window.statusBar().currentMessage())
        self.assertFalse(self.wav.exists(), "The unused room tone is deleted")

    # ----- Reduce Echo
    def test_reduce_echo_menu_opens_the_sound_panel_flow(self):
        import ui_command_catalog
        from sound_panel import DEREVERB_ONE
        window = self.window
        self.assertIn("Reduce Echo (De-reverb)...", menu_texts(window.menuBar()))
        self.assertIn("reduce_echo_de_reverb", ui_command_catalog.UI_COMMANDS)
        panel, opened = window.sound_panel, []
        with mock.patch.object(panel, "_dereverb_clicked", lambda: opened.append(list(panel.clip_ids))):
            window._selected_clip_ids = lambda: [self.refs["v1a"]]
            try:
                action = next(action for _id, action, _scope in window._command_actions
                              if action.text() == "Reduce Echo (De-reverb)...")
                action.trigger()
                self.assertEqual(opened, [[self.refs["v1a"]]], "The panel's flow, for the selected clip")
                window._selected_clip_ids = lambda: []
                window.reduce_echo_selected()
                self.assertEqual(len(opened), 1)
                self.assertEqual(window.statusBar().currentMessage(), DEREVERB_ONE)
            finally:
                del window._selected_clip_ids


if __name__ == "__main__":
    unittest.main()
