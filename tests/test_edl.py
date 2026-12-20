"""CMX 3600 EDL export: events, channels, timecode, speed, skipped items."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from edl import project_to_edl, reel_name
from effects import Graphic
from project import Clip, Editor, Project, Source, Track


def source(source_id, name, audio=True):
    return Source(source_id, f"C:/footage/{name}", name, "Video", 60_000, True, audio, 1920, 1080, 30.0)


class EdlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def project(self, fps=30):
        project = Project.new()
        project.name = "Trip cut"
        project.fps = fps
        project.sources = [source("a", "Interview A-cam.mp4"), source("b", "broll_02.mov", audio=False)]
        video = next(t.id for t in project.tracks if t.kind == "Video")
        project.tracks.append(Track("a-x", "A9", "Audio"))
        project.clips = [Clip("c1", "a", video, 0, 1000, 2000),
                         Clip("c2", "b", video, 2000, 500, 1500, speed=2.0)]
        return Editor(project)

    def test_events_channels_timecode_and_speed(self):
        editor = self.project()
        text, skipped = project_to_edl(editor.project)
        lines = text.splitlines()
        self.assertEqual(lines[:2], ["TITLE: Trip cut", "FCM: NON-DROP FRAME"])
        events = [line for line in lines if line[:3].isdigit()]
        self.assertEqual(events[0].split(), ["001", "INTERVIE", "B", "C", "00:00:01:00", "00:00:03:00",
                                             "00:00:00:00", "00:00:02:00"])
        self.assertEqual(events[1].split(), ["002", "BROLL02", "V", "C", "00:00:00:15", "00:00:03:15",
                                             "00:00:02:00", "00:00:03:15"])
        self.assertIn("M2   BROLL02  060.0    00:00:00:15", lines)
        self.assertIn("* FROM CLIP NAME: Interview A-cam.mp4", lines)
        self.assertEqual(skipped, {})
        editor.unlink_audio("c1")
        events = [line.split() for line in project_to_edl(editor.project)[0].splitlines() if line[:3].isdigit()]
        self.assertEqual([(e[1], e[2]) for e in events], [("INTERVIE", "V"), ("INTERVIE", "A"), ("BROLL02", "V")])
        self.assertEqual(events[0][4:], events[1][4:], "Unlinked sound keeps the same source and record times")

    def test_ntsc_rate_and_skipped_items(self):
        editor = self.project(fps="30000/1001")
        upper = editor.add_track("Video")
        editor.add_graphic(Graphic(text="Title"), upper, 0, 1000, "Title")
        editor.project.clip("c1").in_ms = 40_000
        text, skipped = project_to_edl(editor.project)
        events = [line.split() for line in text.splitlines() if line[:3].isdigit()]
        self.assertEqual(events[0][4], "00:00:39:29", "40 s at 29.97 fps = frame 1199, NON-DROP base 30")
        self.assertEqual(skipped, {"other video/audio tracks": 1})
        self.assertEqual(reel_name("C:/x/!!.mp4"), "AX")

    def test_menu_entry(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom-edl-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                texts = [a.text() for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()]
                self.assertIn("Export EDL (CMX 3600)...", texts)
            finally:
                window.live_preview.stop()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
