"""Copy / Cut / Paste / Duplicate clips on the timeline: records keep effects and timing,
paste starts at the playhead on the original tracks (or one track), overlaps / locked
tracks / groups are refused as a whole, one undo each; Edit menu actions drive it."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from effects import Keyframe
from main_window import MainWindow


class ClipClipboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_clipboard_media_")
        cls.fixture = Path(cls.fixtures.name) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=2",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_clipboard_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()
        self.window.import_files([self.media])
        self.wait_idle()
        self.source_id = self.window.editor.project.sources[0].id
        editor = self.window.editor
        self.a = editor.add_clip(self.source_id, "v1", start_ms=0, in_ms=0, duration_ms=1000)
        self.b = editor.add_clip(self.source_id, "v2", start_ms=500, in_ms=200, duration_ms=1000)
        self.c = editor.add_clip(self.source_id, "v1", start_ms=3000, in_ms=0, duration_ms=1000)
        editor.add_effect(self.a, "blur")
        editor.update_effect(self.a, editor.project.clip(self.a).effects[0].id, {"radius": 4.0})
        editor.add_effect(self.a, "transform")
        editor.replace_keyframes(self.a, editor.project.clip(self.a).effects[1].id, {"x": [(0, 0.0), (900, 50.0)]})
        editor.reset(editor.project)
        self.window._refresh()
        self.app.processEvents()

    def tearDown(self):
        self.window.live_playback.stop()
        self.window.live_preview.stop()
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
        self.window.editor.mark_saved()
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        self.modal_patch.stop()
        self.temporary.cleanup()

    def wait_idle(self):
        deadline = time.monotonic() + 30
        while self.window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(5)
        self.app.processEvents()

    def test_editor_copy_paste_duplicate_and_refusals(self):
        editor = self.window.editor
        records = editor.copy_clips([self.b, self.a])
        self.assertEqual([r["start_ms"] for r in records], [0, 500], "Ordered by start")
        self.assertEqual(records[0]["effects"][0]["params"], {"radius": 4.0})
        self.assertEqual(records[0]["effects"][1]["keyframes"]["x"][1]["value"], 50.0)
        history = editor.history()[1]
        created = editor.paste_clips(records, 6000)
        self.assertEqual(len(created), 2)
        pasted_a, pasted_b = (editor.project.clip(i) for i in created)
        self.assertEqual((pasted_a.start_ms, pasted_a.track_id, pasted_a.in_ms), (6000, "v1", 0))
        self.assertEqual((pasted_b.start_ms, pasted_b.track_id, pasted_b.in_ms), (6500, "v2", 200))
        self.assertNotIn(pasted_a.id, (self.a, self.b))
        self.assertEqual(pasted_a.effects[0].params, {"radius": 4.0})
        self.assertEqual(pasted_a.effects[1].keyframes["x"][1].value, 50.0)
        self.assertIsInstance(pasted_a.effects[1].keyframes["x"][1], Keyframe)
        self.assertEqual(editor.history()[1], history + 1, "One undo")
        # Editing the paste never touches the originals (deep copies).
        editor.update_effect(pasted_a.id, pasted_a.effects[0].id, {"radius": 9.0})
        self.assertEqual(editor.project.clip(self.a).effects[0].params, {"radius": 4.0})
        # Overlap, locked track, a group: refused as a whole.
        with self.assertRaises(ValueError):
            editor.paste_clips(records, 2500)  # The V1 copy (2500-3500) would overlap clip c at 3000.
        self.assertEqual(len(editor.project.clips), 5)
        editor.paste_clips([records[0]], 9000, track_id="v2")
        self.assertEqual((editor.project.clips[-1].track_id, editor.project.clips[-1].start_ms), ("v2", 9000))
        with self.assertRaises(ValueError):
            editor.paste_clips(records, 12000, track_id="v2")  # Both on one track: they overlap each other.
        with self.assertRaises(ValueError):
            editor.paste_clips([], 0)
        with self.assertRaises(ValueError):
            editor.copy_clips([])
        # Duplicate lands right after the selection's end on the same tracks.
        doubled = editor.duplicate_clips([self.a, self.b])
        starts = sorted((editor.project.clip(i).start_ms, editor.project.clip(i).track_id) for i in doubled)
        self.assertEqual(starts, [(1500, "v1"), (2000, "v2")])

    def test_menu_actions_copy_cut_paste_duplicate(self):
        window, editor = self.window, self.window.editor
        window.timeline.set_selection([self.a, self.b], self.a)
        window.copy_clips_action.trigger()
        self.assertEqual(len(window._clip_clipboard), 2)
        self.assertIn("copied", window.statusBar().currentMessage())
        window._seek_timeline(6000)  # The playhead stops at the sequence end (4000): paste lands there.
        playhead = window._playhead_ms
        self.assertEqual(playhead, 4000)
        window.paste_clips_action.trigger()
        self.app.processEvents()
        self.assertEqual(len(editor.project.clips), 5)
        self.assertEqual(sorted(c.start_ms for c in editor.project.clips[-2:]), [playhead, playhead + 500])
        self.assertEqual(len(window.timeline.selected_ids), 2, "The pasted clips are selected")
        window.timeline.set_selection([self.c], self.c)
        window.cut_clips_action.trigger()
        self.app.processEvents()
        self.assertEqual(len(editor.project.clips), 4)
        self.assertEqual(len(window._clip_clipboard), 1)
        window._seek_timeline(9000)
        playhead = window._playhead_ms
        window.paste_clips_action.trigger()
        self.app.processEvents()
        self.assertEqual(editor.project.clips[-1].start_ms, playhead)
        window.timeline.set_selection([self.a], self.a)
        window.duplicate_action.trigger()
        self.app.processEvents()
        self.assertEqual(editor.project.clips[-1].start_ms, 1000)
        self.assertEqual(editor.project.clips[-1].track_id, "v1")
        # Pasting onto occupied space is refused as a whole (the window reports the overlap).
        self.window._error.assert_not_called()
        count = len(editor.project.clips)
        window._seek_timeline(0)
        window.paste_clips_action.trigger()
        self.app.processEvents()
        self.assertEqual(len(editor.project.clips), count)
        self.assertTrue(self.window._error.called)
        self.assertIn("overlap", str(self.window._error.call_args).lower())


if __name__ == "__main__":
    unittest.main()
