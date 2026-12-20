"""Lift / Extract the Timeline In/Out range on all tracks, one undo each."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from project import Clip, Editor, Marker, Project, Source, Track


def source(source_id, duration=20000):
    return Source(source_id, f"C:/media/{source_id}.mp4", source_id, "Video", duration, True, True, 1920, 1080, 30.0)


class LiftExtractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self):
        project = Project.new()
        project.sources = [source("a"), source("b"), source("m")]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.tracks.append(Track("a-mus", "A9", "Audio"))
        project.clips = [Clip("v1", "a", video, 0, 1000, 4000),        # 0-4 s, source 1-5 s
                         Clip("v2", "b", video, 4000, 0, 4000),        # 4-8 s
                         Clip("mus", "m", "a-mus", 0, 0, 8000)]           # 0-8 s
        project.markers = [Marker("k1", 5000, "after"), Marker("k0", 1000, "before")]
        project.timeline_in_ms, project.timeline_out_ms = 3000, 5000
        return Editor(project)

    def spans(self, editor, track):
        return sorted((c.start_ms, c.end_ms, c.source_id, c.in_ms) for c in editor.project.clips if c.track_id == track)

    def test_lift_leaves_gap_and_undo_restores(self):
        editor = self.editor()
        before = editor.project.to_dict()
        video = editor.project.clips[0].track_id
        self.assertEqual(editor.lift_range(), 3)
        self.assertEqual(self.spans(editor, video), [(0, 3000, "a", 1000), (5000, 8000, "b", 1000)])
        self.assertEqual(self.spans(editor, "a-mus"), [(0, 3000, "m", 0), (5000, 8000, "m", 5000)])
        self.assertEqual((editor.project.timeline_in_ms, editor.project.timeline_out_ms), (0, None))
        labels, index = editor.history()
        self.assertEqual(labels[index], "Lift range")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)

    def test_extract_closes_gap_on_all_tracks_and_moves_markers(self):
        editor = self.editor()
        video = editor.project.clips[0].track_id
        editor.extract_range()
        self.assertEqual(self.spans(editor, video), [(0, 3000, "a", 1000), (3000, 6000, "b", 1000)])
        self.assertEqual(self.spans(editor, "a-mus"), [(0, 3000, "m", 0), (3000, 6000, "m", 5000)])
        self.assertEqual(editor.project.duration_ms, 6000)
        self.assertEqual(sorted(m.position_ms for m in editor.project.markers), [1000, 3000])
        editor.undo()
        self.assertEqual(editor.project.duration_ms, 8000)

    def test_sped_clip_keeps_correct_source_frames(self):
        editor = self.editor()
        editor.set_clip_speed("mus", 2.0)  # 0-4 s on the timeline shows source 0-8 s
        editor.set_timeline_range(1000, 2000)
        editor.lift_range()
        right = max((c for c in editor.project.clips if c.track_id == "a-mus"), key=lambda c: c.start_ms)
        self.assertEqual((right.start_ms, right.in_ms), (2000, 4000), "Source advances 2 s per timeline second")
        editor.undo()
        editor.extract_range(1000, 2000)
        right = max((c for c in editor.project.clips if c.track_id == "a-mus"), key=lambda c: c.start_ms)
        self.assertEqual((right.start_ms, right.in_ms), (1000, 4000), "Ripple split is speed-correct too")

    def test_locked_tracks_and_missing_range(self):
        editor = self.editor()
        editor.set_track_state("a-mus", locked=True)
        editor.lift_range()
        self.assertEqual(self.spans(editor, "a-mus"), [(0, 8000, "m", 0)], "Lift leaves locked tracks alone")
        editor.undo()
        with self.assertRaisesRegex(ValueError, "locked"):
            editor.extract_range()
        editor.set_timeline_range()
        before = editor.project.to_dict()
        for operation in (editor.lift_range, editor.extract_range):
            with self.assertRaisesRegex(ValueError, "Mark Timeline In and Out"):
                operation()
        self.assertEqual(editor.project.to_dict(), before)

    def test_menu_actions_present(self):
        import tempfile
        from pathlib import Path
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom-lift-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                actions = {a.text(): a for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()}
                self.assertEqual(actions["Lift Timeline Range (leave gap)"].shortcut().toString(), ";")
                self.assertEqual(actions["Extract Timeline Range (close gap)"].shortcut().toString(), "'")
            finally:
                window.live_preview.stop()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
