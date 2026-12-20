"""Insert / Overwrite edits: ripple + sync, trims/splits, speed-aware, one undo."""

import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from project import Clip, Editor, Project, Source, Track


def source(ident, duration=60000):
    return Source(id=ident, path=f"C:/x/{ident}.mp4", name=ident, media_type="Video", duration_ms=duration,
                  has_video=True, has_audio=True, width=320, height=180, fps=30)


class ThreePointTests(unittest.TestCase):
    def editor(self):
        project = Project.new()
        project.sources = [source("a"), source("b")]
        project.sources[1].source_in_ms, project.sources[1].source_out_ms = 10000, 12000   # 2 s selection.
        video = next(t.id for t in project.tracks if t.kind == "Video")
        audio = next(t.id for t in project.tracks if t.kind == "Audio")
        project.clips = [Clip("v1", "a", video, 0, 0, 4000), Clip("v2", "a", video, 4000, 4000, 4000),
                         Clip("a1", "a", audio, 0, 0, 8000)]
        return Editor(project), video, audio

    def spans(self, editor, track):
        return sorted((c.start_ms, c.end_ms, c.in_ms) for c in editor.project.clips if c.track_id == track)

    def test_insert_splits_ripples_all_unlocked_tracks_and_is_one_undo(self):
        editor, video, audio = self.editor()
        before = editor.project.to_dict()
        depth = len(editor._undo)
        new = editor.insert_edit("b", video, 2000)
        self.assertEqual(len(editor._undo), depth + 1)
        self.assertEqual(editor.history()[0][-1], "Insert edit")
        self.assertEqual(self.spans(editor, video), [(0, 2000, 0), (2000, 4000, 10000), (4000, 6000, 2000), (6000, 10000, 4000)])
        self.assertEqual(self.spans(editor, audio), [(0, 2000, 0), (4000, 10000, 2000)], "Audio kept in sync")
        self.assertEqual(editor.project.clip(new).in_ms, 10000)
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)

    def test_locked_track_is_not_moved_or_split(self):
        editor, video, audio = self.editor()
        editor.set_track_state(audio, locked=True)
        editor.insert_edit("b", video, 2000)
        self.assertEqual(self.spans(editor, audio), [(0, 8000, 0)])

    def test_overwrite_trims_splits_and_removes_on_target_track_only(self):
        editor, video, audio = self.editor()
        editor.overwrite_edit("b", video, 3000)   # Covers 3-5 s.
        self.assertEqual(self.spans(editor, video), [(0, 3000, 0), (3000, 5000, 10000), (5000, 8000, 5000)])
        self.assertEqual(self.spans(editor, audio), [(0, 8000, 0)], "Other tracks untouched")
        inside, video2, _ = self.editor()
        inside.overwrite_edit("b", video2, 1000)  # Inside v1: split both sides.
        self.assertEqual(self.spans(inside, video2), [(0, 1000, 0), (1000, 3000, 10000), (3000, 4000, 3000), (4000, 8000, 4000)])
        covered, video3, _ = self.editor()
        covered.project  # noqa: B018
        covered.set_source_range("b", 0, 4000)
        covered.overwrite_edit("b", video3, 4000)  # Exactly replaces v2.
        self.assertNotIn("v2", [c.id for c in covered.project.clips])
        reopened = Project.from_dict(json.loads(json.dumps(covered.project.to_dict())))
        self.assertEqual(reopened.to_dict(), covered.project.to_dict())

    def test_speed_aware_trim_and_errors(self):
        editor, video, _audio = self.editor()
        editor.set_clip_speed("v2", 2.0)          # v2: 4-6 s on the timeline, source 4-8 s.
        editor.overwrite_edit("b", video, 3000)   # 3-5 s: trims 1 s off v2's start.
        v2 = editor.project.clip("v2")
        self.assertEqual((v2.start_ms, v2.in_ms, v2.duration_ms, v2.effect_offset_ms), (5000, 6000, 1000, 1000))
        with self.assertRaises(ValueError):
            editor.insert_edit("b", "missing-track", 0)
        editor.project.sources[1].has_audio = False
        audio_only = Track("only-audio", "A9", "Audio")
        editor.project.tracks.append(audio_only)
        with self.assertRaisesRegex(ValueError, "no sound"):
            editor.overwrite_edit("b", "only-audio", 0)


class ThreePointWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_buttons_use_selected_source_target_track_and_playhead(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom-3pt-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                editor, video, _audio = ThreePointTests().editor()
                window.editor = editor
                window._refresh()
                window._selected_source = "b"
                window.track_combo.setCurrentIndex(window.track_combo.findData(video))
                window._playhead_ms = 2000
                window.insert_button.click()
                self.assertTrue(any(c.in_ms == 10000 and c.start_ms == 2000 for c in window.editor.project.clips))
                self.assertIn("Inserted", window.statusBar().currentMessage())
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
