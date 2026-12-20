"""The whole Shorts path in one run: import a talking clip, Reframe for Vertical (switch to
1080x1920, follow the masked subject), Auto Captions with a spoken-word colour, export - and
the exported frame holds the subject in view, the caption, and the lit word."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import media_engine as engine
import tracking
import transcription

FIXTURE_GRAPH = ("color=c=black:s=320x180:r=10:d=3[bg];color=c=white:s=40x40:r=10:d=3[sq];"
                 "[bg][sq]overlay=x='40+30*t':y='60+10*t':shortest=1,format=yuv420p[v];"
                 "sine=frequency=330:sample_rate=48000:duration=3[a]")
WORDS = [[100, 400, "Hello"], [400, 700, "world."], [900, 1200, "This"], [1200, 1500, "is"], [1500, 1900, "fine"]]


def count_pixels(path, predicate, stride=2):
    image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
    total = 0
    for y in range(0, image.height(), stride):
        for x in range(0, image.width(), stride):
            value = image.pixel(x, y)
            if predicate((value >> 16) & 255, (value >> 8) & 255, value & 255):
                total += 1
    return total


@unittest.skipUnless(shutil.which("ffmpeg") and tracking.available(), "FFmpeg and OpenCV needed")
class ShortsPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_shorts_media_")
        cls.fixture = Path(cls.fixtures.name) / "talk.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-filter_complex", FIXTURE_GRAPH, "-map", "[v]",
                        "-map", "[a]", "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.fixture)],
                       check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def wait_idle(self, window):
        deadline = time.monotonic() + 120
        while window.job and time.monotonic() < deadline:
            self.app.processEvents()
            QTest.qWait(10)
        self.app.processEvents()
        self.assertIsNone(window.job)

    def test_import_reframe_caption_export(self):
        from main_window import MainWindow
        with tempfile.TemporaryDirectory(prefix="cutroom_shorts_") as folder:
            root = Path(folder)
            media = root / "talk.mp4"
            shutil.copyfile(self.fixture, media)
            model = root / "ggml-fake.bin"
            model.write_bytes(b"0" * 2_000_000)
            window = MainWindow(data_dir=root / "appdata", offer_recovery=False)
            window._error = Mock()
            window.show()
            self.app.processEvents()
            modal = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
            modal.start()
            env = patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": str(model)})
            env.start()
            try:
                window.editor.set_sequence_settings(width=320, height=180, fps=10)
                window.editor.mark_saved()
                window._refresh()
                window.import_files([media])
                self.wait_idle(window)
                editor = window.editor
                source_id = editor.project.sources[0].id
                clip_id = editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=3000)
                editor.reset(editor.project)
                window._refresh()
                window.timeline.set_selected(clip_id)
                window._seek_timeline(0)
                # 1. Reframe: mask the subject, switch to vertical, follow it.
                window._edit(lambda: editor.add_effect(clip_id, "mask"))
                mask_id = editor.project.clip(clip_id).effects[0].id
                window._edit(lambda: editor.update_effect(clip_id, mask_id,
                                                          {"x": 40 / 320, "y": 60 / 180, "w": 40 / 320, "h": 40 / 180}))

                def accept_reframe(dialog):
                    _dialog, switch_box, follow_box, remove_box, smoothing = window._reframe_dialog
                    smoothing.setValue(0)
                    return QDialog.DialogCode.Accepted
                with patch.object(QDialog, "exec", new=accept_reframe):
                    window.reframe_dialog()
                self.wait_idle(window)
                self.assertEqual((editor.project.width, editor.project.height), (1080, 1920))
                # 2. Auto Captions on the (now vertical) sequence with a yellow highlight.
                window.timeline.set_selected(clip_id)

                def fake_transcribe(path, model, *, language="auto", cancel_event=None, progress=None, **options):
                    return [list(word) for word in WORDS]

                def accept_captions(dialog):
                    _dialog, _model, _language, colour_combo = window._auto_captions_dialog
                    colour_combo.setCurrentIndex(colour_combo.findData("#ffd54a"))
                    return QDialog.DialogCode.Accepted
                with patch.object(transcription, "has_whisper_filter", return_value=True), \
                        patch.object(transcription, "transcribe", side_effect=fake_transcribe), \
                        patch.object(QDialog, "exec", new=accept_captions):
                    window.auto_captions_dialog()
                    self.wait_idle(window)
                captions = [c for c in editor.project.clips if c.id != clip_id]
                self.assertEqual(len(captions), 2)
                caption_graphic = editor.project.source(captions[1].source_id).graphic
                self.assertEqual(caption_graphic.highlight_color, "#ffd54a")
                self.assertGreater(caption_graphic.width, 500, "Captions are laid out for the vertical sequence")
                # 3. Export the vertical sequence (at preview height to keep the test quick) and look at 1.0 s.
                output = root / "short.mp4"
                engine.render_project(editor.project, output, height=540)
                probe = engine.probe_media(output)
                self.assertEqual(probe.height, 540)
                self.assertLessEqual(abs(probe.width - 304), 2, "9:16 output")
                self.assertTrue(probe.has_audio)
                frame = root / "frame.png"
                subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-ss", "1.0", "-i", str(output), "-frames:v", "1",
                                str(frame)], check=True, capture_output=True, timeout=60, **engine._process_options())
                white = count_pixels(frame, lambda r, g, b: r > 220 and g > 220 and b > 220, stride=4)
                # Thin yellow glyphs lose saturation to 4:2:0 chroma in the H.264 export, so count every
                # second pixel with a chroma-tolerant "yellowish" test rather than a strict yellow.
                yellow = count_pixels(frame, lambda r, g, b: r > 150 and g > 120 and b < 150 and r - b > 60)
                self.assertGreater(white, 300, "The subject (white square) fills a good part of the vertical frame")
                self.assertGreater(yellow, 20, "The spoken word is lit in yellow at 1.0 s")
                window._error.assert_not_called()
            finally:
                env.stop()
                modal.stop()
                window.live_playback.stop()
                window.live_preview.stop()
                if window.job:
                    window.job.cancel()
                    self.wait_idle(window)
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
