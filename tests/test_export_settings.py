"""Export settings require confirmation and pass quality through the encoder."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMessageBox

from export_dialog import ExportDialog
from media_engine import EXPORT_PRESETS, MediaError, _run_render, probe_media, render_project
from project import Clip, Project


class ExportSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-export-dialog-")
        self.root = Path(self.temporary.name)
        self.project = Project.new("Vertical edit")
        self.project.width, self.project.height, self.project.fps = 1080, 1920, 25
        self.dialog = ExportDialog(self.project, initial={"path": str(self.root / "vertical.mp4")})
        self.dialog.show()
        self.app.processEvents()

    def tearDown(self):
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_default_match_sequence_stays_vertical_and_dialog_cancel_writes_nothing(self):
        values = self.dialog.settings()
        self.assertEqual((values["width"], values["height"], values["fps"]), (1080, 1920, 25))
        self.assertIn("9:16", self.dialog.effective_label.text())
        self.assertIn("25 fps", self.dialog.effective_label.text())
        self.assertIn(str(self.root / "vertical.mp4"), self.dialog.output_path_label.text())
        self.assertIn("CRF 18", self.dialog.quality_label.text())
        self.assertEqual(self.dialog.resolution_combo.currentText(), "Match Sequence")
        self.assertFalse(self.dialog.width_spin.isEnabled())
        QTest.mouseClick(self.dialog.cancel_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_native_browse_and_custom_values_are_visible_and_retained(self):
        target = self.root / "selected filename.mp4"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(target), "")) as browse:
            QTest.mouseClick(self.dialog.browse_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.dialog.settings()["path"], str(target))
        self.assertEqual(browse.call_args.kwargs["options"], QFileDialog.Option.DontConfirmOverwrite)
        self.assertFalse(browse.call_args.kwargs["options"] & QFileDialog.Option.DontUseNativeDialog)
        self.dialog.quality_combo.setCurrentText("Small File")
        self.dialog.resolution_combo.setCurrentText("Custom")
        self.dialog.width_spin.setValue(720)
        self.dialog.height_spin.setValue(1280)
        self.dialog.fps_combo.setCurrentText("Custom")
        self.dialog.fps_spin.setValue(30)
        self.assertIn("CRF 28", self.dialog.quality_label.text())
        self.assertIn("720 x 1280", self.dialog.effective_label.text())
        values = self.dialog.settings()
        restored = ExportDialog(self.project, initial=values)
        try:
            self.assertEqual(restored.settings(), values)
            restored.set_error("The folder became unavailable. Choose another folder and retry.")
            self.assertIn("Choose another folder", restored.error_label.text())
            self.assertEqual(restored.quality_combo.currentText(), "Small File")
        finally:
            restored.close()

    def test_final_suffixed_overwrite_is_explicit_and_declining_preserves_output(self):
        existing = self.root / "completed.mp4"
        existing.write_bytes(b"completed output must remain")
        self.dialog.file_name.setText("completed")
        with patch("export_dialog.ask_existing_output", return_value="cancel") as ask:
            QTest.mouseClick(self.dialog.export_button, Qt.MouseButton.LeftButton)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(str(ask.call_args.args[1]), str(existing))
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Rejected)
        self.assertFalse(self.dialog.settings()["overwrite"])
        self.assertEqual(existing.read_bytes(), b"completed output must remain")
        with patch("export_dialog.ask_existing_output", return_value="replace"):
            QTest.mouseClick(self.dialog.export_button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(self.dialog.settings()["overwrite"])
        self.assertEqual(existing.read_bytes(), b"completed output must remain", "The dialog must not start rendering.")

    def test_invalid_destination_dimensions_and_reserved_names_do_not_accept(self):
        self.dialog.folder.setText(str(self.root / "missing"))
        self.dialog.accept()
        self.assertIn("does not exist", self.dialog.error_label.text())
        self.dialog.folder.setText(str(self.root))
        self.dialog.file_name.setText("NUL.mp4")
        self.dialog.accept()
        self.assertIn("reserved", self.dialog.error_label.text())
        self.dialog.file_name.setText("valid.mp4")
        self.dialog.resolution_combo.setCurrentText("Custom")
        self.dialog.width_spin.setValue(1079)
        self.dialog.accept()
        self.assertIn("even", self.dialog.error_label.text())
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "Existing FFmpeg required")
    def test_presets_reach_real_encoder_and_match_vertical_sequence(self):
        source_path = self.root / "source.mp4"
        result = subprocess.run([
            shutil.which("ffmpeg"), "-v", "error", "-nostdin", "-y", "-f", "lavfi", "-i",
            "testsrc2=size=160x90:rate=12:duration=1", "-c:v", "libx264", "-threads", "1",
            "-crf", "10", "-pix_fmt", "yuv420p", str(source_path),
        ], capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", errors="replace"))
        source = probe_media(source_path)
        before_hash = hashlib.sha256(source_path.read_bytes()).digest()
        self.project.width, self.project.height, self.project.fps = 90, 160, 12
        self.project.sources = [source]
        self.project.clips = [Clip("source", source.id, "v1", 0, 0, 1000)]
        commands = []
        def capture(command, *args):
            commands.append(command)
            return _run_render(command, *args)
        paths = []
        with patch("media_engine._run_render", side_effect=capture):
            for quality in ("High", "Small File"):
                path = self.root / f"quality-{quality}.mp4"
                render_project(self.project, path, quality=quality)
                paths.append(path)
                output = probe_media(path)
                self.assertEqual((output.width, output.height), (90, 160))
                self.assertAlmostEqual(output.fps, 12)
        self.assertEqual([command[command.index("-crf") + 1] for command in commands], ["18", "28"])
        self.assertNotEqual(paths[0].read_bytes(), paths[1].read_bytes())
        self.assertEqual(before_hash, hashlib.sha256(source_path.read_bytes()).digest())
        self.assertEqual(EXPORT_PRESETS["Standard"]["crf"], 23)
        with self.assertRaisesRegex(MediaError, "Choose High"):
            render_project(self.project, self.root / "invalid-quality.mp4", quality="unregistered")
        source_dialog = ExportDialog(self.project, initial={"path": str(source_path)})
        try:
            source_dialog.accept()
            self.assertIn("source media", source_dialog.error_label.text())
            self.assertEqual(source_dialog.result(), QDialog.DialogCode.Rejected)
        finally:
            source_dialog.close()


if __name__ == "__main__":
    unittest.main()
