"""Export captions from the editable caption track (falls back to markers)."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QFileDialog

from motion_templates import default_caption
from project import Editor, Project
from subtitles import caption_track_cues, cues_to_sidecar, parse_sidecar


class CaptionExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def editor(self):
        project = Project.new()
        project.width, project.height = 320, 180
        editor = Editor(project)
        cues = [(0, 1200, "Hello\nworld"), (1200, 2500, "سلام دنیا"), (3000, 4000, "مرحبا بالعالم")]
        editor.insert_caption_template(default_caption(editor.project), cues)
        return editor, cues

    def test_caption_track_cues_roundtrip_srt_and_vtt(self):
        editor, cues = self.editor()
        self.assertEqual(caption_track_cues(editor.project), cues)
        for fmt in ("srt", "vtt"):
            exported = cues_to_sidecar(cues, fmt)
            self.assertIn("Hello\nworld", exported, "Line breaks are written inside the cue")
            parsed = parse_sidecar(exported)
            self.assertEqual([(start, end) for start, end, _ in parsed], [(s, e) for s, e, _ in cues])
            # The existing importer joins a cue's lines with a space (unchanged behaviour).
            self.assertEqual([text for _, _, text in parsed], [text.replace("\n", " ") for _, _, text in cues])
        with self.assertRaises(ValueError):
            cues_to_sidecar([], "srt")

    def test_window_export_prefers_caption_track(self):
        from main_window import MainWindow
        editor, cues = self.editor()
        with tempfile.TemporaryDirectory(prefix="cutroom-captions-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                window.editor.reset(editor.project, saved=True)
                window._refresh()
                target = Path(directory) / "out.srt"
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")):
                    window.export_sidecar("srt")
                text = target.read_text(encoding="utf-8")
                self.assertIn("سلام دنیا", text)
                self.assertIn("from the caption track", window.statusBar().currentMessage())
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
