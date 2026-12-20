"""The window side of plan v2 B4: a long recording's waveform shows its first minutes while the rest is read,
the open scopes follow live playback at a limited rate, and Add Transition at Cut offers a slow start and end."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from project import Clip, Project
import scopes
import transitions
import waveforms


def run(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", *args], check=True, capture_output=True,
                   timeout=60, **engine._process_options())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
class B4WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-b4-window-")
        cls.root = Path(cls.directory.name)
        run("-f", "lavfi", "-i", "sine=frequency=300:duration=3", "-c:a", "pcm_s16le", str(cls.root / "talk.wav"))
        for name, color in (("red", "red"), ("blue", "blue")):
            run("-f", "lavfi", "-i", f"color=c={color}:s=160x90:r=30:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                str(cls.root / f"{name}.mp4"))

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def setUp(self):
        from main_window import MainWindow
        self.data = tempfile.TemporaryDirectory(prefix="cutroom-b4-window-data-")
        self.window = MainWindow(data_dir=Path(self.data.name) / "appdata", offer_recovery=False)
        self.window._error = Mock()

    def tearDown(self):
        window = self.window
        job = window._waveform_job
        if job is not None:
            job.cancel()
            job.wait(5000)
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()
        self.data.cleanup()

    def pump(self, condition, seconds=20.0) -> bool:
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        return condition()

    # -- waveforms ---------------------------------------------------------------------------------------------
    def test_a_long_recording_shows_its_first_minutes_before_the_whole_waveform_is_read(self):
        window = self.window
        release = threading.Event()
        calls = []
        first = waveforms.Peaks(bytes([200]) * 300)  # The first 3 s read so far.
        whole = waveforms.Peaks(bytes([200]) * 300 + bytes([10]) * 300)

        def slow_loader(cache_dir, path, cancel_event=None, partial=None):
            calls.append(partial)
            if partial is not None:
                partial(first)
            release.wait(20)  # The rest of the file is still being read.
            return whole

        project = Project.new()
        project.sources = [engine.probe_media(self.root / "talk.wav")]
        source = project.sources[0]
        track = next(t.id for t in project.tracks if t.kind == "Audio")
        project.clips = [Clip("talk", source.id, track, 0, 0, 3000)]
        with patch.object(waveforms, "load_or_compute", slow_loader):
            window.editor.reset(project, saved=True)
            window._refresh()
            self.assertTrue(self.pump(lambda: source.id in window.timeline.waveforms),
                            "The part read so far is drawn while the loader still runs")
            self.assertIsNotNone(calls[0], "The window asks for the part read so far")
            self.assertIsNotNone(window._waveform_job, "Still reading the rest")
            self.assertEqual(bytes(window.timeline.waveforms[source.id]), bytes(first))
            window.timeline.grab()  # The timeline draws the partial waveform without error.
            release.set()
            self.assertTrue(self.pump(lambda: window._waveform_job is None))
        self.assertEqual(bytes(window.timeline.waveforms[source.id]), bytes(whole))
        self.assertNotIn(source.id, window._waveform_failed)

    def test_a_read_that_fails_after_a_part_was_shown_takes_the_part_away(self):
        window = self.window

        def failing_loader(cache_dir, path, cancel_event=None, partial=None):
            partial(waveforms.Peaks(bytes([200]) * 100))
            time.sleep(.2)
            raise engine.MediaError("The sound could not be read.")

        project = Project.new()
        project.sources = [engine.probe_media(self.root / "talk.wav")]
        source = project.sources[0]
        track = next(t.id for t in project.tracks if t.kind == "Audio")
        project.clips = [Clip("talk", source.id, track, 0, 0, 3000)]
        with patch.object(waveforms, "load_or_compute", failing_loader):
            window.editor.reset(project, saved=True)
            window._refresh()
            self.assertTrue(self.pump(lambda: source.id in window._waveform_failed))
            self.assertTrue(self.pump(lambda: window._waveform_job is None))
        self.assertNotIn(source.id, window.timeline.waveforms, "A waveform that ends early would look like silence")

    # -- scopes while playing ----------------------------------------------------------------------------------
    def test_scopes_follow_live_playback_at_most_8_frames_a_second(self):
        window = self.window
        window.show()
        window.show_scopes()
        self.app.processEvents()
        panel = window._visible_scopes()
        self.assertIsNotNone(panel, "The Scopes panel is open and visible")
        window._mode = "timeline"
        image = QImage(64, 36, QImage.Format.Format_RGB888)
        image.fill(0x3366CC)
        clock = [1000.0]
        analysed = []
        original = panel.update_image
        window.live_preview.request = Mock(side_effect=AssertionError("no extra decode while playing"))
        with patch.object(scopes.time, "monotonic", side_effect=lambda: clock[0]), \
                patch.object(panel, "update_image", side_effect=lambda img, label="": (analysed.append(img),
                                                                                       original(img, label))):
            for frame in range(32):  # One second of 32 fps playback (steps exact in binary: 1/32 s).
                window._live_playback_frame(image, frame * 31)
                clock[0] += 0.03125
            self.assertEqual(len(analysed), 8, "At most 8 frames a second are analysed")
            self.assertIs(analysed[0], image, "The frame playback shows is the one analysed")
            self.assertEqual(panel.result["width"], 64)
            self.assertIn("Playing", panel.caption.text())
            # Paused: the paused frame is analysed at once, as before (no rate limit).
            count = len(analysed)
            window._update_scopes("Paused frame")
            window._update_scopes("Paused frame")
            self.assertEqual(len(analysed), count + (2 if not window.preview.canvas.image.isNull() else 0))
        window.live_preview.request.assert_not_called()

    def test_hidden_scopes_take_no_playback_frames(self):
        window = self.window
        window._mode = "timeline"
        image = QImage(32, 18, QImage.Format.Format_RGB888)
        image.fill(0)
        with patch.object(scopes.ScopesWidget, "update_playing", side_effect=AssertionError("not shown")):
            window._live_playback_frame(image, 0)  # The panel was never built: nothing analysed.

    # -- Add Transition at Cut: easing ---------------------------------------------------------------------------
    def transition_project(self):
        project = Project.new()
        project.width, project.height, project.fps = 160, 90, 30
        project.sources = [engine.probe_media(self.root / "red.mp4"), engine.probe_media(self.root / "blue.mp4")]
        track = next(t.id for t in project.tracks if t.kind == "Video")
        project.clips = [Clip("out", project.sources[0].id, track, 0, 1000, 1000),
                         Clip("in", project.sources[1].id, track, 1000, 1000, 1000)]
        return project

    def add_with_dialog(self, kind, easing):
        window = self.window
        window.editor.reset(self.transition_project(), saved=True)
        window._refresh()
        window.timeline.set_selected("in")
        window._playhead_ms = 1000
        seen = {}

        def accept():
            kinds, speed = window._transition_kind, window._transition_easing
            kinds.setCurrentIndex(kinds.findData(kind))
            seen["choices"] = [speed.itemData(i) for i in range(speed.count())]
            seen["enabled"] = speed.isEnabled()
            if speed.isEnabled():
                speed.setCurrentIndex(speed.findData(easing))
            seen["default"] = window._transition_easing.currentData()
            return QDialog.DialogCode.Accepted
        depth = len(window.editor._undo)
        with patch.object(QDialog, "exec", side_effect=accept):
            window.add_transition_at_cut()
        return depth, seen

    def test_the_dialog_s_slow_start_and_end_reaches_the_transition_in_one_undo(self):
        window = self.window
        depth, seen = self.add_with_dialog("circle_open", "ease_in_out")
        self.assertEqual(seen["choices"], list(transitions.EASINGS))
        self.assertTrue(seen["enabled"])
        self.assertEqual(len(window.editor._undo), depth + 1, "One undo step")
        effect = next(e for e in window.editor.project.clip("in").effects if e.kind == "xfade")
        self.assertEqual(effect.params["transition"], "circleopen")
        self.assertEqual(effect.params["easing"], "ease_in_out")
        labels, _current = window.editor.history()
        self.assertEqual(labels[-1], "Add transition")
        self.assertIn("transition.add", window.editor.history_commands()[-1])
        self.assertIn("slow start and end", window.statusBar().currentMessage())
        stack = window.effects_panel.stack  # The incoming clip is selected: its xfade is listed by name.
        self.assertIn("Transition", [stack.item(i).text() for i in range(stack.count())])
        window.editor.undo()
        self.assertFalse([e for e in window.editor.project.clip("in").effects if e.kind == "xfade"])

    def test_the_default_is_even_speed_and_kinds_without_an_eased_form_cannot_choose_it(self):
        window = self.window
        depth, seen = self.add_with_dialog("circle_open", "linear")
        self.assertEqual(seen["default"], "linear")
        effect = next(e for e in window.editor.project.clip("in").effects if e.kind == "xfade")
        self.assertEqual(effect.params["easing"], "linear")
        self.assertEqual(len(window.editor._undo), depth + 1)
        _depth, seen = self.add_with_dialog("dissolve_grain", "ease_in_out")
        self.assertFalse(seen["enabled"], "Grainy Dissolve has no eased form")
        self.assertEqual(seen["default"], "linear")
        effect = next(e for e in window.editor.project.clip("in").effects if e.kind == "xfade")
        self.assertEqual(effect.params["easing"], "linear")
        # Exactly the dialog's kinds whose xfade transition has an eased form (transitions.EASED) offer it.
        kinds = window._transition_kind
        speed = window._transition_easing
        offered = []
        for index in range(kinds.count()):
            kinds.setCurrentIndex(index)
            if speed.isEnabled():
                offered.append(kinds.itemData(index))
        expected = [key for key, value in transitions.XFADE_KINDS.items() if value[0] in transitions.EASED]
        self.assertEqual(sorted(offered), sorted(expected))
        self.assertIn("circle_open", offered)


if __name__ == "__main__":
    unittest.main()
