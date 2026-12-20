"""Audio Mixer window: strips for sound tracks only, fader/pan/mute/solo change the track state
(one undo each) and therefore the shared audio graph."""

import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import Clip, Editor, Project, Source


class AudioMixerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_strips_change_track_mix(self):
        import main_window
        with tempfile.TemporaryDirectory() as folder:
            for name in ("talk.mp4", "music.wav"):
                (Path(folder) / name).write_bytes(b"")
            project = Project.new()
            project.sources = [Source("t", f"{folder}/talk.mp4", "talk", "Video", 5000, True, True, 64, 36, 30),
                               Source("m", f"{folder}/music.wav", "music", "Audio", 5000, False, True)]
            project.clips = [Clip("v", "t", "v1", 0, 0, 3000), Clip("a", "m", "a1", 0, 0, 3000)]
            window = main_window.MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            original = QDialog.exec
            try:
                window.editor = Editor(project)
                self.assertEqual([t.id for t in window.mixer_tracks()], ["v1", "a1", "a2"], "Sound tracks only")

                def operate(dialog):
                    _dialog, strips = window._mixer
                    depth = len(window.editor._undo)
                    strips["a1"]["fader"].setValue(-60)
                    strips["a1"]["pan"].setValue(-50)
                    strips["a1"]["commit"]()
                    self.assertEqual(len(window.editor._undo), depth + 1, "Fader + pan release: one undo")
                    strips["v1"]["mute"].setChecked(True)
                    strips["a2"]["solo"].setChecked(True)
                    return QDialog.DialogCode.Accepted
                QDialog.exec = operate
                window.show_audio_mixer()
                tracks = {t.id: t for t in window.editor.project.tracks}
                self.assertEqual((tracks["a1"].gain_db, tracks["a1"].pan), (-6.0, -0.5))
                self.assertTrue(tracks["v1"].muted)
                self.assertTrue(tracks["a2"].solo)
                graph = engine._build_graph(window.editor.project, 64, 36, include_video=False)[1]
                self.assertNotIn("adelay", graph, "Solo on an empty track silences the others, like the mix rule")
                window.editor.undo()
                window.editor.undo()
                window.editor.undo()
                self.assertEqual((window.editor.project.track("a1").gain_db, window.editor.project.track("v1").muted),
                                 (0.0, False))
            finally:
                QDialog.exec = original
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
