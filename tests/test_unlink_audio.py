"""Unlink / link picture and sound; J/L cuts via independent trims; render
plays the sound exactly once (never doubled, never lost)."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import media_engine as engine
from project import Clip, Editor, Project


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class UnlinkAudioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-unlink-")
        cls.root = Path(cls.directory.name)
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "color=c=gray:s=64x36:r=30:d=4",
                        "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000:duration=4,volume=2",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest",
                        str(cls.root / "talk.mov")], check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        project.sources = [engine.probe_media(self.root / "talk.mov")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("pic", project.sources[0].id, video, 0, 0, 4000, audio_gain_db=-3.0)]
        return Editor(project)

    def loudness(self, project):
        output = engine.render_project(project, self.root / f"u{os.urandom(3).hex()}.mp4")
        return engine.analyze_loudness(output)["integrated_lufs"]

    def test_unlink_keeps_sound_once_and_link_restores(self):
        editor = self.editor()
        linked = self.loudness(editor.project)
        before = editor.project.to_dict()
        sound_id = editor.unlink_audio("pic")
        sound = editor.project.clip(sound_id)
        self.assertEqual(editor.project.track(sound.track_id).kind, "Audio")
        self.assertEqual((sound.start_ms, sound.in_ms, sound.duration_ms, sound.audio_gain_db), (0, 0, 4000, -3.0))
        self.assertFalse(editor.project.clip("pic").sound)
        self.assertAlmostEqual(self.loudness(editor.project), linked, delta=0.3, msg="Sound plays once, same level")
        labels, index = editor.history()
        self.assertEqual(labels[index], "Unlink audio")
        editor.remove_clip(sound_id)
        output = engine.render_project(editor.project, self.root / "silent.mp4")
        with self.assertRaises((ValueError, engine.MediaError)):
            level = engine.analyze_loudness(output)["integrated_lufs"]
            if level < -60:
                raise ValueError("silent")
        editor.undo()
        editor.link_audio("pic", sound_id)
        self.assertEqual(editor.project.to_dict()["clips"], before["clips"])
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertTrue(reopened.clip("pic").sound)

    def test_j_cut_trims_sound_independently_and_link_refuses_out_of_sync(self):
        editor = self.editor()
        sound_id = editor.unlink_audio("pic")
        editor.trim_clip(sound_id, 0, 3000)  # L/J cut: sound now ends 1 s before the picture.
        self.assertEqual(editor.project.clip("pic").duration_ms, 4000, "Picture untouched")
        self.assertEqual(editor.project.clip(sound_id).duration_ms, 3000)
        with self.assertRaisesRegex(ValueError, "no longer the same span"):
            editor.link_audio("pic", sound_id)
        with self.assertRaisesRegex(ValueError, "no linked sound"):
            editor.unlink_audio("pic")
        legacy = editor.project.to_dict()
        for clip in legacy["clips"]:
            clip.pop("sound")
        self.assertTrue(all(c.sound for c in Project.from_dict(legacy).clips), "Old projects: sound on")

    def test_menu_unlink_then_link(self):
        from PySide6.QtCore import QPoint
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)

        def clip_menu(clip_id):
            """The clip's right-click menu: {entry: enabled} for the separate / join entries."""
            window.timeline.set_selected(clip_id)
            window._timeline_context_menu(clip_id, QPoint(0, 0))
            menu = window._context_menu
            entries = {a.text().split("\t")[0]: a.isEnabled() for a in menu.actions()
                       if a.text().startswith(("Separate Audio", "Join Audio"))}
            menu.close()
            return entries

        try:
            window._replace_project(self.editor().project, saved=True)
            # Owner item 52 c: separating audio and video is offered on the clip itself (right-click).
            self.assertEqual(clip_menu("pic"), {"Separate Audio from Video (Unlink)": True,
                                                "Join Audio and Video Again (Link)": False})
            video_track = window.editor.project.track(window.editor.project.clip("pic").track_id)
            video_track.locked = True  # The engine refuses edits on a locked track: no entry that would fail.
            self.assertFalse(clip_menu("pic")["Separate Audio from Video (Unlink)"])
            video_track.locked = False
            window.timeline.set_selected("pic")
            window.unlink_selected_audio()
            self.assertFalse(window.editor.project.clip("pic").sound)
            self.assertEqual(len(window.editor.project.clips), 2)
            sound_id = next(c.id for c in window.editor.project.clips if c.id != "pic")
            self.assertEqual(clip_menu("pic"), {"Separate Audio from Video (Unlink)": False,
                                                "Join Audio and Video Again (Link)": True})
            self.assertEqual(clip_menu(sound_id), {"Separate Audio from Video (Unlink)": False,
                                                   "Join Audio and Video Again (Link)": True})
            # Join is offered only for a pair the engine joins (same source, start, In, length and speed, on
            # unlocked tracks): after a J/L cut, or on a locked track, the entry is disabled instead of failing.
            join = "Join Audio and Video Again (Link)"
            self.assertTrue(window._edit(lambda: window.editor.trim_clip(sound_id, 0, 3000)))
            self.assertEqual((clip_menu("pic")[join], clip_menu(sound_id)[join]), (False, False))
            window.editor.undo()
            window._refresh()
            self.assertTrue(clip_menu("pic")[join])
            audio_track = window.editor.project.track(window.editor.project.clip(sound_id).track_id)
            audio_track.locked = True
            self.assertEqual((clip_menu("pic")[join], clip_menu(sound_id)[join]), (False, False))
            audio_track.locked = False
            window.timeline.set_selected(sound_id)
            window.link_selected_audio()  # Joining works from the sound clip too.
            self.assertTrue(window.editor.project.clip("pic").sound)
            self.assertEqual(len(window.editor.project.clips), 1)
            texts = [a.text() for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()]
            self.assertIn("Separate Audio from Video (Unlink)", texts)
            self.assertIn("Join Audio and Video Again (Link)", texts)
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
