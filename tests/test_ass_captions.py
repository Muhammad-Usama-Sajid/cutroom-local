"""ASS/SSA caption import and export: detection, override tags, line breaks, BOM,
Urdu text, FFmpeg can read what we write, menu wiring."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
from project import Marker, Project
from subtitles import cues_to_sidecar, markers_to_sidecar, parse_sidecar, sidecar_format

REAL_WORLD = "﻿" + r"""[Script Info]
Title: sample
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,48,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Comment: 0,0:00:00.00,0:00:05.00,Default,,0,0,0,,This is a note, not a caption
Dialogue: 0,0:00:03.50,0:00:05.25,Default,,0,0,0,,{\i1}Second{\i0} line, with commas, kept
Dialogue: 0,0:00:01.00,0:00:02.40,Default,Ali,0,0,0,,{\an8\c&H00FFFF&}First\Nline\hhere
Dialogue: 1,0:00:06.00,0:00:07.00,Default,,0,0,0,,{\p1}m 0 0 l 100 0 100 100{\p0}
Dialogue: 0,0:01:02.03,1:00:00.00,Default,,0,0,0,,سلام دنیا \{literal\}
"""


class AssCaptionTests(unittest.TestCase):
    def test_detects_and_parses_a_real_world_script(self):
        self.assertEqual(sidecar_format(REAL_WORLD), "ass")
        self.assertEqual(sidecar_format("WEBVTT\n\n00:01.000 --> 00:02.000\nx\n"), "vtt")
        self.assertEqual(sidecar_format("1\n00:00:01,000 --> 00:00:02,000\nx\n"), "srt")
        cues = parse_sidecar(REAL_WORLD)
        self.assertEqual(cues[0], (1000, 2400, "Ali: First line here"),
                         "Override tags dropped, \\N and \\h handled; the Name field is kept as the speaker")
        self.assertEqual(cues[1], (3500, 5250, "Second line, with commas, kept"), "Commas in Text kept; sorted by time")
        self.assertEqual(cues[2], (62030, 3_600_000, "سلام دنیا {literal}"), "Urdu kept, escaped braces restored")
        self.assertEqual(len(cues), 3, "Comment: lines and vector drawings ({\\p1}) are not captions")

    def test_round_trip_and_ffmpeg_reads_our_file(self):
        cues = [(0, 1500, "Hello {world}"), (1504, 3000, "Two\nlines"), (3_599_994, 3_600_000, "اردو")]
        text = cues_to_sidecar(cues, "ass", width=1080, height=1920)
        self.assertIn("PlayResX: 1080", text)
        self.assertIn("PlayResY: 1920", text)
        self.assertIn(r"Two\Nlines", text)
        back = parse_sidecar(text)
        self.assertEqual([c[2] for c in back], ["Hello {world}", "Two lines", "اردو"])
        self.assertEqual([c[:2] for c in back], [(0, 1500), (1500, 3000), (3_599_990, 3_600_000)],
                         "Centisecond precision (rounded to nearest)")
        if shutil.which("ffmpeg"):
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "out.ass"
                path.write_text(text, encoding="utf-8")
                srt = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-i", str(path), "-f", "srt", "-"],
                                     check=True, capture_output=True, timeout=60, **engine._process_options()
                                     ).stdout.decode("utf-8")
                self.assertEqual([c[:2] for c in parse_sidecar(srt)], [c[:2] for c in back], "FFmpeg agrees on timing")
                self.assertIn("اردو", srt)

    def test_markers_export_and_invalid_scripts(self):
        project = Project.new()
        project.markers = [Marker("m1", 0, "Intro"), Marker("m2", 2000, "Outro")]
        text = markers_to_sidecar(project, "ass")
        self.assertEqual([c[2] for c in parse_sidecar(text)], ["Intro", "Outro"])
        bad_order = "[Events]\nDialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,x\n"
        with self.assertRaises(ValueError):
            parse_sidecar(bad_order)
        with self.assertRaises(ValueError):
            parse_sidecar("[Events]\nFormat: Layer, Start, End, Text\nDialogue: 0,0:00:03.00,0:00:02.00,x\n")
        with self.assertRaises(ValueError):
            parse_sidecar("[Events]\nFormat: Layer, Start, End, Text\nDialogue: 0,0:00:01.0,0:00:02.00,x\n")
        with self.assertRaises(ValueError):
            parse_sidecar("[Script Info]\nTitle: empty\n[Events]\nFormat: Layer, Start, End, Text\n")
        with self.assertRaises(ValueError):
            cues_to_sidecar([(0, 1000, "x")], "sub")

    def test_menu_offers_ass_export_and_import_filter(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        import main_window
        self.assertIn("*.ass", main_window.MainWindow.SIDECAR_FILTER)
        with tempfile.TemporaryDirectory() as folder:
            window = main_window.MainWindow(data_dir=Path(folder), offer_recovery=False)
            try:
                titles = [a.text() for a in window.findChildren(main_window.QAction)]
                self.assertTrue(any("Export Captions as ASS" in t for t in titles), titles[:5])
                target = Path(folder) / "caps.ass"
                window.editor.project.markers = [Marker("m1", 0, "Hello")]
                original = vars(main_window.QFileDialog)["getSaveFileName"]  # As stored: put back unchanged
                main_window.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (str(target), ""))
                try:
                    window.export_sidecar("ass")
                finally:
                    main_window.QFileDialog.getSaveFileName = original
                self.assertEqual(parse_sidecar(target.read_text(encoding="utf-8"))[0][2], "Hello")
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
