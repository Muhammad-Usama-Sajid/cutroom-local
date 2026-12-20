"""FCP 7 XML (xmeml) export: well-formed, NTSC rate, frame-exact clip items, shared file
elements, pathurl, sound tracks, Time Remap speed, markers, generated layers left out."""

import os
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from effects import Graphic
from project import Clip, Editor, Marker, Project, Source
from xml_export import project_to_xml


class XmlExportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        for name in ("interview.mp4", "music.wav"):
            (root / name).write_bytes(b"")
        project = Project.new()
        project.name, project.fps, project.width, project.height = "Story", "30000/1001", 1920, 1080
        project.sources = [
            Source("cam", str(root / "interview.mp4"), "Interview", "Video", 60_060, True, True, 1920, 1080, 29.97),
            Source("mus", str(root / "music.wav"), "Music", "Audio", 120_000, False, True),
        ]
        project.clips = [Clip("c1", "cam", "v1", 1001, 5005, 3003), Clip("c2", "cam", "v1", 4004, 20_020, 2002),
                         Clip("m1", "mus", "a1", 0, 0, 6006)]
        project.clips[1].speed = 2.0
        project.markers = [Marker("k", 2002, "Key line")]
        self.editor = Editor(project)
        self.editor.add_graphic(Graphic(text="Title"), "v2", 500, 1500, "Lower third")
        self.root = root

    def tearDown(self):
        self.folder.cleanup()

    def test_document_frames_files_speed_and_markers(self):
        text, skipped = project_to_xml(self.editor.project)
        self.assertTrue(text.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n'))
        root = ET.fromstring(text.split("\n", 2)[2])
        self.assertEqual((root.tag, root.get("version")), ("xmeml", "4"))
        sequence = root.find("sequence")
        self.assertEqual((sequence.findtext("rate/timebase"), sequence.findtext("rate/ntsc")), ("30", "TRUE"))
        self.assertEqual(sequence.findtext("duration"), "180")  # 6006 ms at 29.97
        video_tracks = sequence.findall("media/video/track")
        self.assertEqual(len(video_tracks), 2)
        items = video_tracks[0].findall("clipitem")
        self.assertEqual([(i.findtext("start"), i.findtext("end"), i.findtext("in"), i.findtext("out")) for i in items],
                         [("30", "120", "150", "240"), ("120", "180", "600", "720")])
        self.assertEqual(video_tracks[1].findall("clipitem"), [], "Title left out")
        self.assertEqual(skipped, {"generated layer (text)": 1})
        first_file, second_file = items[0].find("file"), items[1].find("file")
        self.assertEqual(first_file.get("id"), second_file.get("id"))
        self.assertTrue(first_file.findtext("pathurl").startswith("file://localhost/"))
        self.assertTrue(first_file.findtext("pathurl").endswith("/interview.mp4"))
        self.assertIsNone(second_file.find("pathurl"), "Later uses reference the file by id only")
        self.assertEqual(first_file.findtext("duration"), "1800")
        speed = {p.findtext("parameterid"): p.findtext("value") for p in items[1].findall("filter/effect/parameter")}
        self.assertEqual((items[1].findtext("filter/effect/effectid"), speed["speed"]), ("timeremap", "200.0"))
        audio_tracks = sequence.findall("media/audio/track")
        self.assertEqual([len(t.findall("clipitem")) for t in audio_tracks], [2, 1, 0], "V1 sound, A1, A2")
        self.assertEqual(audio_tracks[0].findtext("clipitem/sourcetrack/mediatype"), "audio")
        self.assertEqual(audio_tracks[1].findtext("clipitem/file/pathurl")[-9:], "music.wav")
        self.assertEqual([(m.findtext("name"), m.findtext("in")) for m in sequence.findall("marker")],
                         [("Key line", "60")])

    def test_pal_rate_and_window_export(self):
        self.editor.project.fps = 25
        sequence = ET.fromstring(project_to_xml(self.editor.project)[0].split("\n", 2)[2]).find("sequence")
        self.assertEqual((sequence.findtext("rate/timebase"), sequence.findtext("rate/ntsc")), ("25", "FALSE"))
        from PySide6.QtWidgets import QApplication, QFileDialog
        app = QApplication.instance() or QApplication([])
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QFileDialog)["getSaveFileName"]  # As stored: put back unchanged
        try:
            window.editor = self.editor
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(self.root / "seq"), ""))
            window.export_xml()
            self.assertTrue((self.root / "seq.xml").read_text(encoding="utf-8").startswith("<?xml"))
            self.assertIn("left out", window.statusBar().currentMessage())
        finally:
            QFileDialog.getSaveFileName = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
