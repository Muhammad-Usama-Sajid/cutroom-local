"""The window's side of plan v2 B3b: the Audio Cleanup dialog opens with the two new settings (De-ess and Voice
denoise, as whole percentages), and the Voice denoise model the owner chose is kept between runs - also when the
Preferences dialog is saved afterwards.
"""

import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QDoubleSpinBox

import audio_cleanup
from command_fixtures import _source
from main_window import MainWindow
from preferences import Preferences, load_preferences, save_preferences


class SoundWindowWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_sound_wiring_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = mock.Mock()
        editor = self.window.editor
        voice = editor.add_source(_source("src-voice", "voice.wav", "Audio", 20000, False, True))
        self.clip = editor.add_clip(voice, "a1", start_ms=0, in_ms=0, duration_ms=5000)
        editor.mark_saved()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_audio_cleanup_opens_with_a_box_for_every_setting(self):
        seen = {}

        def look(dialog):
            boxes = dialog.findChildren(QDoubleSpinBox)
            seen["count"] = len(boxes)
            seen["whole"] = [box for box in boxes if box.suffix() == " %" and box.decimals() == 0]
            return QDialog.DialogCode.Rejected

        self.window.timeline.selected_clip_id = self.clip
        with mock.patch.object(QDialog, "exec", new=look):
            self.window.audio_cleanup_selected()
        self.assertEqual(seen.get("count"), len(audio_cleanup.LIMITS), "One box per setting; none missing")
        self.assertIn("deess", audio_cleanup.LIMITS)
        self.assertIn("voice_denoise", audio_cleanup.LIMITS)
        self.assertEqual(len(seen["whole"]), 2, "De-ess and Voice denoise in whole percent")

    def test_the_chosen_model_is_kept_and_survives_the_preferences_dialog(self):
        model = self.root / "sh.rnnn"
        model.write_text("fake model", encoding="utf-8")
        self.window.sound_panel.rnnoiseModelChosen.emit(str(model))
        self.assertEqual(load_preferences(self.window.preferences_path).rnnoise_model, str(model))
        with mock.patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            self.window.show_preferences()
        self.assertEqual(load_preferences(self.window.preferences_path).rnnoise_model, str(model),
                         "Saving Preferences keeps the Voice denoise model")

    def test_the_kept_model_is_used_again_at_the_next_start(self):
        data = self.root / "second"
        save_preferences(data / "preferences.json", Preferences(rnnoise_model="C:/Models/sh.rnnn"))
        with mock.patch.object(audio_cleanup, "set_rnnoise_model") as used:
            window = MainWindow(data_dir=data, offer_recovery=False)
        try:
            used.assert_called_once_with("C:/Models/sh.rnnn")
        finally:
            window.live_playback.stop()
            window.live_preview.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_a_bad_value_is_dropped(self):
        path = self.root / "prefs.json"
        save_preferences(path, Preferences(rnnoise_model=12))
        self.assertEqual(load_preferences(path).rnnoise_model, "")
        import json
        from preferences import FORMAT, VERSION
        path.write_text(json.dumps({"format": FORMAT, "version": VERSION,
                                    "values": {"show_home_at_start": "yes", "rnnoise_model": ["x"]}}), encoding="utf-8")
        loaded = load_preferences(path)
        self.assertIs(loaded.show_home_at_start, False, "A damaged file cannot switch the Home page on")
        self.assertEqual(loaded.rnnoise_model, "")


if __name__ == "__main__":
    unittest.main()
