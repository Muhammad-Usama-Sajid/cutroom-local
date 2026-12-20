"""Per-clip audio gain and fades in data, engine rendering, and the Inspector."""

import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from media_engine import probe_media, render_project
from main_window import MainWindow
from project import Editor, Project


class AudioClipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_audio_media_")
        cls.tone = Path(cls.fixtures.name) / "tone.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
             "-c:v", "libx264", "-threads", "1", "-crf", "18", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.tone)],
            check=True, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def project_with_clip(self, copied_media: Path):
        project = Project.new("Audio stage")
        project.width, project.height, project.fps = 160, 90, 10
        source = probe_media(copied_media)
        project.sources = [source]
        project.validate()
        editor = Editor(project)
        clip_id = editor.add_clip(source.id, "v1", 0)
        return editor.project, clip_id

    def media_copy(self):
        copy = Path(self.__class__.fixtures.name) / f"media-{id(self)}.mp4"
        shutil.copyfile(self.tone, copy)
        return copy

    def samples(self, path: Path, seconds: float, duration: float = 0.1) -> list[int]:
        ffmpeg = shutil.which("ffmpeg")
        options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        result = subprocess.run(
            [ffmpeg, "-v", "error", "-nostdin", "-ss", str(seconds), "-i", str(path),
             "-t", str(duration), "-vn", "-ar", "48000", "-ac", "1", "-f", "s16le", "pipe:1"],
            capture_output=True, timeout=45, **options,
        )
        if result.returncode:
            raise AssertionError(result.stderr.decode("utf-8", errors="replace"))
        data = result.stdout
        return [int.from_bytes(data[i:i + 2], "little", signed=True) for i in range(0, len(data) - 1, 2)]

    def strength(self, output: Path, seconds: float) -> float:
        values = self.samples(output, seconds)
        return math.sqrt(sum(value * value for value in values) / max(1, len(values)))


class AudioProjectTests(AudioClipTests):
    def test_gain_fades_validate_undo_and_persist(self):
        media = self.media_copy()
        _project, clip_id = self.project_with_clip(media)
        editor = Editor(_project)
        editor.set_clip_audio(clip_id, gain_db=-12.5)
        self.assertEqual(editor.project.clip(clip_id).audio_gain_db, -12.5)
        editor.set_clip_audio(clip_id, fade_in_ms=400, fade_out_ms=800)
        self.assertEqual(editor.project.clip(clip_id).audio_fade_in_ms, 400)
        self.assertEqual(editor.project.clip(clip_id).audio_fade_out_ms, 800)
        persisted = Project.from_dict(editor.project.to_dict())
        self.assertEqual(persisted.clip(clip_id).audio_fade_out_ms, 800)
        self.assertEqual(persisted.clip(clip_id).audio_gain_db, -12.5)
        editor.undo()
        self.assertEqual(editor.project.clip(clip_id).audio_fade_in_ms, 0)
        self.assertEqual(editor.project.clip(clip_id).audio_fade_out_ms, 0)
        editor.undo()
        self.assertEqual(editor.project.clip(clip_id).audio_gain_db, 0.0)
        editor.redo()
        self.assertEqual(editor.project.clip(clip_id).audio_gain_db, -12.5)
        for bad in (-70.0, 30.0):
            with self.assertRaises(ValueError):
                editor.set_clip_audio(clip_id, gain_db=bad)
        with self.assertRaises(ValueError):
            editor.set_clip_audio(clip_id, fade_in_ms=-1)
        with self.assertRaises(ValueError):
            editor.set_clip_audio(clip_id, fade_out_ms="0.5")


class AudioEngineTests(AudioClipTests):
    def test_rendered_gain_and_fades_match_the_graph(self):
        changed, clip_id = self.project_with_clip(self.media_copy())
        changed.clip(clip_id).audio_gain_db = -6.0
        changed.clip(clip_id).audio_fade_in_ms = 400
        changed.clip(clip_id).audio_fade_out_ms = 800
        changed.validate()
        plain, _plain_clip = self.project_with_clip(self.media_copy())
        changed_output, plain_output = self.render_dir() / "changed.mp4", self.render_dir() / "plain.mp4"
        render_project(changed, changed_output)
        render_project(plain, plain_output)
        # -6 dB gain halves the amplitude in the constant region.
        ratio = self.strength(changed_output, 1.0) / self.strength(plain_output, 1.0)
        self.assertAlmostEqual(ratio, 0.5, delta=0.15)
        # Fade-in creates a quiet start; fade-out decays toward the clip end.
        self.assertLess(self.strength(changed_output, 0.05), 0.6 * self.strength(changed_output, 0.9))
        self.assertLess(self.strength(changed_output, 1.85), 0.4 * self.strength(changed_output, 0.9))

    def render_dir(self):
        directory = Path(self.__class__.fixtures.name) / f"render-{id(self)}"
        directory.mkdir(parents=True, exist_ok=True)
        return directory


class AudioUiTests(AudioClipTests):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_audio_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "tone.mp4"
        shutil.copyfile(self.tone, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window.show()
        self.app.processEvents()
        self.window._error = Mock()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        if self.window.job:
            self.window.job.cancel()
            deadline = time.monotonic() + 30
            while self.window.job and time.monotonic() < deadline:
                self.app.processEvents()
                QTest.qWait(5)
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
        self.assertIsNone(self.window.job)

    def add_clip(self):
        self.window.import_files([self.media])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        clip_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(clip_id)
        self.app.processEvents()
        return clip_id

    def test_inspector_updates_clip_audio_with_one_undo(self):
        clip_id = self.add_clip()
        self.assertTrue(self.window.audio_gain_spin.isEnabled())
        self.window.audio_gain_spin.setValue(-6.0)
        self.window.audio_gain_spin.editingFinished.emit()
        self.app.processEvents()
        self.wait_idle()
        self.assertEqual(self.window.editor.project.clip(clip_id).audio_gain_db, -6.0)
        self.assertIn("Audio saved", self.window.statusBar().currentMessage())
        # Re-emitting an unchanged value must not create an undo step.
        before = self.window.editor.revision
        self.window.audio_gain_spin.setValue(-6.0)
        self.window.audio_gain_spin.editingFinished.emit()
        self.app.processEvents()
        self.assertEqual(self.window.editor.revision, before)
        self.window.audio_fade_spin_out.setValue(0.5)
        self.window.audio_fade_spin_out.editingFinished.emit()
        self.app.processEvents()
        self.wait_idle()
        self.assertEqual(self.window.editor.project.clip(clip_id).audio_fade_out_ms, 500)
        self.window._edit(self.window.editor.undo)
        self.assertEqual(self.window.editor.project.clip(clip_id).audio_fade_out_ms, 0)
        self.window._error.assert_not_called()

    def test_locked_track_and_no_sound_edit_is_rejected(self):
        clip_id = self.add_clip()
        self.window._edit(lambda: self.window.editor.set_track_state(
            self.window.editor.project.clip(clip_id).track_id, locked=True))
        self.window.audio_gain_spin.setValue(3.0)
        self.window.audio_gain_spin.editingFinished.emit()
        self.app.processEvents()
        self.assertEqual(self.window.editor.project.clip(clip_id).audio_gain_db, 0.0)
        self.assertEqual(self.window._error.call_count, 1)
        self.assertIn("locked", self.window._error.call_args.args[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
