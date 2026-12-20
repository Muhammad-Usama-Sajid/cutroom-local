"""OpenTimelineIO export: valid schema objects, bottom-up tracks, gaps, source ranges, file URLs,
speed as LinearTimeWarp, sound tracks for picture clips, markers, generated layers as gaps."""

import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from effects import Graphic
from otio_export import project_to_otio
from project import Clip, Editor, Marker, Project, Source

KNOWN = {"Timeline.1", "Stack.1", "Track.1", "Clip.1", "Gap.1", "ExternalReference.1", "MissingReference.1",
         "LinearTimeWarp.1", "Marker.2", "TimeRange.1", "RationalTime.1"}


def schemas(node, found):
    if isinstance(node, dict):
        if "OTIO_SCHEMA" in node:
            found.add(node["OTIO_SCHEMA"])
        for value in node.values():
            schemas(value, found)
    elif isinstance(node, list):
        for value in node:
            schemas(value, found)
    return found


def seconds(rational):
    return rational["value"] / rational["rate"]


def track_layout(track):
    """[(name, start_s, duration_s)] on the track, from the children's source_range durations."""
    cursor, layout = 0.0, []
    for child in track["children"]:
        duration = seconds(child["source_range"]["duration"])
        layout.append((child["OTIO_SCHEMA"], child["name"], round(cursor, 4), round(duration, 4)))
        cursor += duration
    return layout


class OtioExportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        for name in ("interview.mp4", "music.wav"):
            (root / name).write_bytes(b"")
        project = Project.new()
        project.name, project.fps = "Story", "30000/1001"
        project.sources = [
            Source("cam", str(root / "interview.mp4"), "Interview", "Video", 60_000, True, True, 1920, 1080, 29.97),
            Source("mus", str(root / "music.wav"), "Music", "Audio", 120_000, False, True),
        ]
        project.clips = [Clip("c1", "cam", "v1", 1000, 5000, 3000), Clip("c2", "cam", "v1", 4000, 20_000, 2000),
                         Clip("m1", "mus", "a1", 0, 0, 6000)]
        project.clips[1].speed = 2.0
        project.clips[1].label = "Fast answer"
        project.markers = [Marker("k", 2500, "Key line")]
        self.editor = Editor(project)
        self.editor.add_graphic(Graphic(text="Title"), "v2", 500, 1500, "Lower third")
        self.root = root

    def tearDown(self):
        self.folder.cleanup()

    def test_structure_timing_media_and_speed(self):
        text, skipped = project_to_otio(self.editor.project)
        data = json.loads(text)
        self.assertEqual(data["OTIO_SCHEMA"], "Timeline.1")
        self.assertLessEqual(schemas(data, set()), KNOWN, "Only standard schema versions")
        tracks = data["tracks"]["children"]
        self.assertEqual([(t["name"], t["kind"]) for t in tracks],
                         [("V1", "Video"), ("V2", "Video"), ("V1 sound", "Audio"), ("A1", "Audio"), ("A2", "Audio")])
        rate = tracks[0]["children"][0]["source_range"]["duration"]["rate"]
        self.assertAlmostEqual(rate, 30000 / 1001)
        self.assertEqual(track_layout(tracks[0]), [("Gap.1", "", 0.0, 1.0), ("Clip.1", "Interview", 1.0, 3.0),
                                                   ("Clip.1", "Fast answer", 4.0, 2.0)])
        first, fast = tracks[0]["children"][1], tracks[0]["children"][2]
        self.assertAlmostEqual(seconds(first["source_range"]["start_time"]), 5.0)
        self.assertEqual(first["media_reference"]["OTIO_SCHEMA"], "ExternalReference.1")
        self.assertTrue(first["media_reference"]["target_url"].startswith("file:///"))
        self.assertTrue(first["media_reference"]["target_url"].endswith("/interview.mp4"))
        self.assertAlmostEqual(seconds(first["media_reference"]["available_range"]["duration"]), 60.0)
        self.assertAlmostEqual(seconds(fast["source_range"]["start_time"]), 20.0)
        self.assertEqual([(e["OTIO_SCHEMA"], e["time_scalar"]) for e in fast["effects"]], [("LinearTimeWarp.1", 2.0)])
        self.assertEqual(track_layout(tracks[1]), [("Gap.1", "", 0.0, 0.5), ("Gap.1", "GFX: Lower third", 0.5, 1.5)])
        self.assertEqual(skipped, {"generated layer (text)": 1})
        self.assertEqual([c["name"] for c in tracks[2]["children"] if c["OTIO_SCHEMA"] == "Clip.1"],
                         ["Interview", "Fast answer"], "Picture clips' sound on its own audio track")
        self.assertEqual(track_layout(tracks[3]), [("Clip.1", "Music", 0.0, 6.0)])
        self.assertEqual(tracks[4]["children"], [])
        (marker,) = data["tracks"]["markers"]
        self.assertEqual((marker["OTIO_SCHEMA"], marker["name"]), ("Marker.2", "Key line"))
        self.assertAlmostEqual(seconds(marker["marked_range"]["start_time"]), 2.5)
        self.assertEqual((marker["color"], marker["comment"]), ("PURPLE", ""), "The marker's own colour (default)")

    def test_a_coloured_range_marker_keeps_its_colour_length_and_comment(self):
        self.editor.update_marker("k", color="green", duration_ms=4000, comment="Surah Al-Fatiha")
        (marker,) = json.loads(project_to_otio(self.editor.project)[0])["tracks"]["markers"]
        self.assertEqual((marker["color"], marker["comment"]), ("GREEN", "Surah Al-Fatiha"))
        self.assertAlmostEqual(seconds(marker["marked_range"]["start_time"]), 2.5, places=2)
        self.assertAlmostEqual(seconds(marker["marked_range"]["duration"]), 4.0, places=2)

    def test_unlinked_sound_and_window_export(self):
        self.editor.project.clips[0].sound = False
        data = json.loads(project_to_otio(self.editor.project)[0])
        sound = next(t for t in data["tracks"]["children"] if t["name"] == "V1 sound")
        self.assertEqual([c["name"] for c in sound["children"] if c["OTIO_SCHEMA"] == "Clip.1"], ["Fast answer"])
        from PySide6.QtWidgets import QApplication, QFileDialog
        app = QApplication.instance() or QApplication([])
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = vars(QFileDialog)["getSaveFileName"]  # As stored: put back unchanged
        try:
            window.editor = self.editor
            target = self.root / "out"
            QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(target), ""))
            window.export_otio()
            written = json.loads((self.root / "out.otio").read_text(encoding="utf-8"))
            self.assertEqual(written["name"], "Story")
            self.assertIn("written as gaps", window.statusBar().currentMessage())
        finally:
            QFileDialog.getSaveFileName = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            app.processEvents()


if __name__ == "__main__":
    unittest.main()
