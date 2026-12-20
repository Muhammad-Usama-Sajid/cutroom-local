"""Transitions at a cut: one undo, real handles, exact shared-graph pixels."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import Clip, Editor, Project
from transitions import adjacent_pair


def run(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *args], check=True, capture_output=True,
                   timeout=60, **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class TransitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-transitions-")
        cls.root = Path(cls.directory.name)
        for name, color, tone in (("red", "red", 400), ("blue", "blue", 600)):
            run("-f", "lavfi", "-i", f"color=c={color}:s=160x90:r=30:d=4", "-f", "lavfi",
                "-i", f"sine=frequency={tone}:duration=4", "-c:v", "libx264", "-pix_fmt", "yuv444p",
                "-qp", "0", "-c:a", "aac", "-shortest", str(cls.root / f"{name}.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self, incoming_in=1000):
        project = Project.new()
        project.width, project.height, project.fps = 160, 90, 30
        project.sources = [engine.probe_media(self.root / "red.mp4"), engine.probe_media(self.root / "blue.mp4")]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("out", project.sources[0].id, track, 0, 1000, 1000),
                         Clip("in", project.sources[1].id, track, 1000, incoming_in, 1000)]
        return Editor(project)

    def pixel(self, project, position, x=80, y=45):
        path = engine.render_frame(project, position, self.root / f"frame-{os.urandom(4).hex()}.png")
        image = QImage(str(path))
        color = image.pixelColor(x, y)
        return color.red(), color.green(), color.blue()

    def test_dissolve_is_one_undo_uses_handles_and_roundtrips(self):
        editor = self.editor()
        before = editor.project.to_dict()
        depth = len(editor._undo)
        editor.add_transition("out", "in", "cross_dissolve", 1000)
        self.assertEqual(len(editor._undo), depth + 1)
        out, inc = editor.project.clip("out"), editor.project.clip("in")
        self.assertEqual((out.start_ms, out.duration_ms), (0, 1500))
        self.assertEqual((inc.start_ms, inc.in_ms, inc.duration_ms, inc.effect_offset_ms), (500, 500, 1500, -500))
        self.assertNotEqual(inc.track_id, out.track_id, "Incoming clip moves to the track above")
        order = [t.id for t in editor.project.tracks]
        self.assertGreater(order.index(inc.track_id), order.index(out.track_id))
        self.assertEqual((out.audio_fade_out_ms, inc.audio_fade_in_ms), (1000, 1000))
        reopened = Project.from_dict(json.loads(json.dumps(editor.project.to_dict())))
        self.assertEqual(reopened.to_dict(), editor.project.to_dict())
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before)

    def test_missing_handles_and_non_adjacent_clips_are_explained(self):
        editor = self.editor(incoming_in=0)
        with self.assertRaisesRegex(ValueError, "Not enough source media"):
            editor.add_transition("out", "in", "cross_dissolve", 1000)
        editor.project.clips[1].start_ms = 1200  # (Direct edit only to build a gap fixture.)
        with self.assertRaisesRegex(ValueError, "straight cut"):
            adjacent_pair(editor.project, "out")

    def test_dissolve_dip_and_wipe_pixels_in_paused_preview(self):
        editor = self.editor()
        editor.add_transition("out", "in", "cross_dissolve", 1000)
        red, green, blue = self.pixel(editor.project, 1000)   # Midpoint: opacity 0.5.
        self.assertLessEqual(abs(red - 128), 3, (red, green, blue))
        self.assertLessEqual(abs(blue - 128), 3, (red, green, blue))
        self.assertGreater(self.pixel(editor.project, 400)[0], 240)   # Before transition: red.
        self.assertGreater(self.pixel(editor.project, 1600)[2], 240)  # After: blue.

        dip = self.editor()
        dip.add_transition("out", "in", "dip_to_black", 1000)
        self.assertLessEqual(max(self.pixel(dip.project, 1000)), 3, "Black at the cut")
        self.assertGreater(self.pixel(dip.project, 300)[0], 240)

        wipe = self.editor()
        wipe.add_transition("out", "in", "wipe_left", 1000)
        left, right = self.pixel(wipe.project, 1000, x=20), self.pixel(wipe.project, 1000, x=140)
        self.assertGreater(left[2], 200, "Left half already wiped to the incoming clip")
        self.assertGreater(right[0], 200, "Right half still shows the outgoing clip")

    def test_paused_preview_and_export_agree_mid_transition(self):
        editor = self.editor()
        editor.add_transition("out", "in", "push_left", 1000)
        paused = QImage(str(engine.render_frame(editor.project, 1000, self.root / "paused-push.png"))).convertToFormat(
            QImage.Format.Format_RGB888)
        output = engine.render_project(editor.project, self.root / "push.mp4")
        frame = self.root / "export-push.png"
        run("-ss", "1.000", "-i", str(output), "-frames:v", "1", str(frame))
        exported = QImage(str(frame)).convertToFormat(QImage.Format.Format_RGB888)
        diff = sum(abs(a - b) for a, b in zip(bytes(paused.constBits()), bytes(exported.constBits())))
        self.assertLess(diff / len(bytes(paused.constBits())), 4.0, "H.264 export matches paused preview")

    def test_dialog_adds_default_dissolve_as_one_undo(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            editor = self.editor()
            window.editor.reset(editor.project, saved=True)
            window._refresh()
            window.timeline.set_selected("in")
            window._playhead_ms = 1000
            depth = len(window.editor._undo)
            with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Accepted):
                window.add_transition_at_cut()
            self.assertEqual(len(window.editor._undo), depth + 1)
            self.assertEqual(window.editor.project.clip("in").start_ms, 500)
            self.assertIn("Cross Dissolve added", window.statusBar().currentMessage())
        finally:
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_start_and_end_alignment_use_one_side_of_the_cut(self):
        # Starts at the cut: no media needed before the incoming In point.
        editor = self.editor(incoming_in=0)
        with self.assertRaisesRegex(ValueError, "centred on the cut"):
            editor.add_transition("out", "in", "cross_dissolve", 1000)
        editor.add_transition("out", "in", "cross_dissolve", 1000, "start")
        out, inc = editor.project.clip("out"), editor.project.clip("in")
        self.assertEqual((out.duration_ms, inc.start_ms, inc.in_ms), (2000, 1000, 0))
        red, mid = self.pixel(editor.project, 900), self.pixel(editor.project, 1500)
        self.assertGreater(red[0], 240)
        self.assertLessEqual(abs(mid[0] - 128), 12, mid)
        self.assertLessEqual(abs(mid[2] - 128), 12, mid)
        # Ends at the cut: the whole dissolve happens before it.
        editor = self.editor()
        editor.add_transition("out", "in", "cross_dissolve", 1000, "end")
        out, inc = editor.project.clip("out"), editor.project.clip("in")
        self.assertEqual((out.duration_ms, inc.start_ms, inc.in_ms), (1000, 0, 0))
        mid, blue = self.pixel(editor.project, 500), self.pixel(editor.project, 1100)
        self.assertLessEqual(abs(mid[0] - 128), 12, mid)
        self.assertGreater(blue[2], 240)
        # Dip to black ending at the cut fades only the outgoing clip.
        editor = self.editor()
        editor.add_transition("out", "in", "dip_to_black", 500, "end")
        self.assertEqual(len(editor.project.clip("in").effects), 0)
        self.assertLessEqual(abs(self.pixel(editor.project, 800)[0] - 102), 10, "Opacity 0.4 at frame 24")
        self.assertLess(self.pixel(editor.project, 967)[0], 30, "Nearly black on the last outgoing frame")
        self.assertGreater(self.pixel(editor.project, 1010)[2], 240, "Incoming starts at full strength")
        with self.assertRaises(ValueError):
            editor.add_transition("out", "in", "cross_dissolve", 400, "middle")


if __name__ == "__main__":
    unittest.main()
