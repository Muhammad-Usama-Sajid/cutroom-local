"""Visible Module 2 controls and Module 1 additions, exercised offscreen."""

import json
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
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QInputDialog, QMessageBox, QPushButton

from effects_panel import GraphicDialog
from export_dialog import ExportDialog
from main_window import MainWindow
from render_ranges import PreparedPreview, destination_for, range_identity


class EffectsUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if not QFontDatabase.families():
            font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "segoeui.ttf"
            if font_path.is_file():
                QFontDatabase.addApplicationFont(str(font_path))
                cls.app.setFont(QFont("Segoe UI", 9))
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg or not shutil.which("ffprobe"):
            raise unittest.SkipTest("Existing FFmpeg and ffprobe are needed for these checks.")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_m2_ui_media_")
        cls.fixture = Path(cls.fixtures.name) / "clip.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=red:s=160x90:r=10:d=1",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1",
             "-c:v", "libx264", "-threads", "1", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.fixture)],
            check=True, capture_output=True, timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_m2_ui_")
        self.root = Path(self.temporary.name)
        self.media = self.root / "clip.mp4"
        shutil.copyfile(self.fixture, self.media)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window._error = Mock()
        self.window.show()
        self.app.processEvents()
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.editor.mark_saved()
        self.window._refresh()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
        if self.window.job:
            self.window.job.cancel()
            self.wait_idle()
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
        self.assertIsNone(self.window.job, "The media worker did not finish.")

    def button(self, text, parent=None):
        return next(button for button in (parent or self.window).findChildren(QPushButton) if button.text() == text)

    def click(self, button):
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.app.processEvents()

    def import_clip(self):
        self.window.import_files([self.media])
        self.wait_idle()
        self.window._error.assert_not_called()
        self.window.media_table.selectRow(0)
        self.app.processEvents()

    def add_clip(self):
        self.import_clip()
        self.click(self.window.add_button)
        clip_id = self.window.editor.project.clips[0].id
        self.window.timeline.set_selected(clip_id)
        self.window.left_tabs.setCurrentIndex(1)
        self.app.processEvents()
        return clip_id

    def add_effect(self, kind):
        panel = self.window.effects_panel
        panel.kind_combo.setCurrentIndex(panel.kind_combo.findData(kind))
        self.click(panel.add_button)
        effect = self.window.editor.project.clip(panel.clip_id).effects[-1]
        self.assertEqual(panel.effect_id, effect.id, "The newly added effect should be selected.")
        return effect.id

    def save_project(self, path):
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.assertTrue(self.window.save(save_as=True))

    def test_media_rename_search_saved_source_range_and_duplicate_identity(self):
        self.import_clip()
        original_path = self.window.editor.project.sources[0].path
        with patch.object(QInputDialog, "getText", return_value=("Interview Alpha", True)):
            self.click(self.button("Rename…"))  # Label shortened in the compact Media Bin row.
        self.assertEqual(self.window.media_table.item(0, 0).text(), "Interview Alpha")
        self.assertEqual(self.window.editor.project.sources[0].path, original_path)
        self.window.media_search.setText("not present")
        self.assertTrue(self.window.media_table.isRowHidden(0))
        self.window.media_search.setText("alpha")
        self.assertFalse(self.window.media_table.isRowHidden(0))
        self.window.source_in_spin.setValue(0.2)
        self.window.source_out_spin.setValue(0.8)
        self.click(self.button("Apply Source Range"))
        self.click(self.window.add_button)
        clip = self.window.editor.project.clips[0]
        self.assertEqual((clip.in_ms, clip.out_ms), (200, 800))
        result = self.window.import_files([self.media, str(self.media).upper()])
        self.assertEqual(len(result.duplicates), 2)
        self.assertEqual(self.window.media_table.rowCount(), 1)
        target = self.root / "source_range.cutroom.json"
        self.save_project(target)
        self.window.new_project()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(target), "")):
            self.window.open_project()
        source = self.window.editor.project.sources[0]
        self.assertEqual((source.name, source.source_in_ms, source.source_out_ms), ("Interview Alpha", 200, 800))
        self.assertEqual(source.path, original_path)
        self.window._error.assert_not_called()

    def test_ordered_effect_controls_apply_bypass_copy_paste_and_single_undo(self):
        clip_id = self.add_clip()
        transform_id = self.add_effect("transform")
        panel = self.window.effects_panel
        before = self.window.editor.revision
        panel.fields["x"].setValue(12)
        panel.fields["scale"].setValue(0.75)
        self.click(panel.apply_button)
        self.assertEqual(self.window.editor.revision, before + 1)
        transform = self.window.editor.project.clip(clip_id).effects[0]
        self.assertEqual((transform.params["x"], transform.params["scale"]), (12, 0.75))
        self.window.undo_action.trigger()
        self.assertEqual(self.window.editor.project.clip(clip_id).effects[0].params["x"], 0)
        self.window.redo_action.trigger()
        for kind in ("color", "mask", "blur"):
            self.add_effect(kind)
        panel.enabled_box.setChecked(False)
        self.assertFalse(self.window.editor.project.clip(clip_id).effects[-1].enabled)
        self.click(self.button("Up", panel))
        self.assertEqual(self.window.editor.project.clip(clip_id).effects[-2].kind, "blur")
        self.click(self.button("Copy", panel))
        self.click(self.button("Paste", panel))
        self.assertEqual(len(self.window.editor.project.clip(clip_id).effects), 8)
        self.assertEqual(len({effect.id for effect in self.window.editor.project.clip(clip_id).effects}), 8)
        self.assertEqual(self.window.editor.project.clip(clip_id).effects[0].id, transform_id)
        self.window._error.assert_not_called()

    def test_keyframe_controls_preserve_selected_parameter_and_clip_relative_time(self):
        clip_id = self.add_clip()
        self.add_effect("transform")
        panel = self.window.effects_panel
        panel.key_param.setCurrentIndex(panel.key_param.findData("opacity"))
        panel.key_time.setValue(0.1)
        panel.fields["opacity"].setValue(0.2)
        panel.interpolation.setCurrentIndex(panel.interpolation.findData("ease_in_out"))
        self.click(panel.add_key_button)
        self.assertEqual(panel.key_param.currentData(), "opacity")
        panel.key_time.setValue(0.5)
        panel.fields["opacity"].setValue(0.9)
        self.click(panel.add_key_button)
        keys = self.window.editor.project.clip(clip_id).effects[0].keyframes["opacity"]
        self.assertEqual([(key.time_ms, key.value) for key in keys], [(100, 0.2), (500, 0.9)])
        self.assertEqual(panel.key_table.rowCount(), 2)
        # A trimmed clip retains keys before its new start. Editing such a key
        # must preserve its absolute clock and its stored interpolation mode.
        self.window.editor.trim_clip(clip_id, 300, 1000)
        self.window._refresh()
        panel.interpolation.setCurrentIndex(panel.interpolation.findData("hold"))
        panel.key_table.selectRow(0)
        self.assertAlmostEqual(panel.key_time.value(), -0.2)
        self.assertEqual(panel.interpolation.currentData(), "ease_in_out")
        panel.fields["opacity"].setValue(0.35)
        self.click(panel.add_key_button)
        keys = self.window.editor.project.clip(clip_id).effects[0].keyframes["opacity"]
        self.assertEqual([(key.time_ms, key.value) for key in keys], [(100, 0.35), (500, 0.9)])
        panel.key_table.selectRow(0)
        self.click(panel.remove_key_button)
        remaining = self.window.editor.project.clip(clip_id).effects[0].keyframes["opacity"]
        self.assertEqual([key.time_ms for key in remaining], [500])
        self.assertEqual(panel.key_param.currentData(), "opacity")
        self.window._error.assert_not_called()

    def test_graphic_dialogs_create_edit_and_reopen_editable_text_and_shape(self):
        self.add_clip()

        def accept_title(dialog):
            dialog.text.setPlainText("Name \u0627\u0631\u062f\u0648")
            dialog.name.setText("Editable lower third")
            dialog.start.setValue(0)
            dialog.duration.setValue(1)
            dialog.track.setCurrentIndex(dialog.track.findData("v2"))
            return QDialog.DialogCode.Accepted

        with patch.object(GraphicDialog, "exec", new=accept_title):
            self.window.add_graphic("text")
        title_id = self.window.timeline.selected_clip_id
        self.assertTrue(self.window.effects_panel.edit_graphic_button.isVisible())
        self.assertEqual(self.window.media_table.rowCount(), 1, "Generated media should not disturb the local-file bin.")

        def accept_edit(dialog):
            dialog.text.setPlainText("Edited name")
            dialog.name.setText("Renamed lower third")
            dialog.color.setText("#00ff00")
            return QDialog.DialogCode.Accepted

        with patch.object(GraphicDialog, "exec", new=accept_edit):
            self.click(self.window.effects_panel.edit_graphic_button)
        source = self.window.editor.project.source(self.window.editor.project.clip(title_id).source_id)
        self.assertEqual((source.graphic.text, source.graphic.color), ("Edited name", "#00ff00"))
        self.assertEqual(source.name, "Renamed lower third")

        def accept_shape(dialog):
            dialog.kind.setCurrentText("ellipse")
            dialog.start.setValue(1)
            dialog.duration.setValue(1)
            dialog.track.setCurrentIndex(dialog.track.findData("v2"))
            return QDialog.DialogCode.Accepted

        with patch.object(GraphicDialog, "exec", new=accept_shape):
            self.window.add_graphic("ellipse")
        target = self.root / "editable_graphics.cutroom.json"
        self.save_project(target)
        self.window.new_project()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(target), "")):
            self.window.open_project()
        graphics = [source for source in self.window.editor.project.sources if source.graphic]
        self.assertEqual([source.graphic.kind for source in graphics], ["text", "ellipse"])
        self.assertEqual(graphics[0].graphic.text, "Edited name")
        self.assertEqual(graphics[0].name, "Renamed lower third")
        self.assertTrue(all(source.path == "" for source in graphics))
        self.window.timeline.set_selected(title_id)
        self.assertTrue(self.window.effects_panel.edit_graphic_button.isVisible())
        self.window._error.assert_not_called()

    def test_version_one_project_opens_in_ui_and_invalid_effect_leaves_edit_intact(self):
        clip_id = self.add_clip()
        data = self.window.editor.project.to_dict()
        data["schema_version"] = 1
        del data["markers"]
        for source in data["sources"]:
            for name in ("graphic", "source_in_ms", "source_out_ms"):
                del source[name]
        for clip in data["clips"]:
            del clip["effects"]
            del clip["effect_offset_ms"]
        target = self.root / "old.cutroom.json"
        target.write_text(json.dumps(data), encoding="utf-8")
        self.window.editor.mark_saved()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(target), "")):
            self.window.open_project()
        self.window.timeline.set_selected(clip_id)
        self.window.left_tabs.setCurrentIndex(1)
        self.add_effect("crop")
        before = self.window.editor.project.to_dict()
        revision = self.window.editor.revision
        self.window.effects_panel.fields["left"].setValue(0.8)
        self.window.effects_panel.fields["right"].setValue(0.8)
        self.click(self.window.effects_panel.apply_button)
        # The invalid gesture is rejected inline; no error dialog or edit occurs.
        self.assertIn("nonempty picture", self.window.effects_panel.feedback_label.text())
        self.window._error.assert_not_called()
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertEqual(self.window.editor.revision, revision)

    def test_fast_preview_has_distinct_cache_and_export_keeps_full_effects(self):
        self.add_clip()
        self.add_effect("color")
        self.window.effects_panel.fields["saturation"].setValue(0.4)
        self.click(self.window.effects_panel.apply_button)
        calls = []

        def fake_render(project, output, **kwargs):
            output = Path(output)
            calls.append((project.to_dict(), output, kwargs))
            shutil.copyfile(self.media, output)
            return output

        def fake_prepare(project, window, directory, **kwargs):
            key = range_identity(project, window, height=kwargs.get("height"),
                                 bypass_effects=kwargs.get("bypass_effects", False))
            output = destination_for(directory, key, kwargs.get("height"))
            fake_render(project, output, **kwargs)
            return PreparedPreview(output, window)

        def accept_export(dialog):
            dialog.file_name.setText("full_effects.mp4")
            dialog.folder.setText(str(self.root))
            dialog.accept()
            return dialog.result()

        with patch("main_window.render_project", side_effect=fake_render), patch("main_window.prepare_range", side_effect=fake_prepare):
            self.window.prepare_timeline(autoplay=False)
            self.wait_idle()
            self.assertNotIn("effects bypassed", self.window.preview.title.text())
            self.window.fast_preview.setChecked(True)
            self.assertTrue(self.window.live_preview.stop(20_000),
                            "The fast-preview toggle must refresh the paused frame asynchronously.")
            self.window.prepare_timeline(autoplay=False)
            self.wait_idle()
            self.assertIn("effects bypassed", self.window.preview.title.text())
            self.assertNotEqual(calls[0][1], calls[1][1])
            self.assertFalse(calls[0][2]["bypass_effects"])
            self.assertTrue(calls[1][2]["bypass_effects"])
            destination = self.root / "full_effects.mp4"
            with patch.object(ExportDialog, "exec", new=accept_export):
                self.window.export_mp4()
            self.wait_idle()
        snapshot, path, kwargs = calls[-1]
        self.assertEqual(path, destination)
        self.assertFalse(kwargs.get("bypass_effects", False))
        # Export Media's starting size, not the preview's: the owner's decision 56 (14 Nov 2026) enlarges a recording
        # smaller than 1080p to 1080p (this 160 x 90 test project exports at 1920 x 1080; before it, its own size).
        import export_defaults
        width, height = export_defaults.default_size(self.window.editor.project)
        self.assertEqual((width, height), (1920, 1080))
        self.assertEqual(kwargs.get("height"), height)
        self.assertEqual(kwargs.get("width"), width)
        self.assertEqual(kwargs["quality"], "High")
        self.assertEqual(snapshot["clips"][0]["effects"][0]["params"]["saturation"], 0.4)
        self.assertTrue(snapshot["clips"][0]["effects"][0]["enabled"])
        self.window._error.assert_not_called()

    def test_main_menu_shortcuts_edit_only_with_timeline_focus(self):
        clip_id = self.add_clip()
        self.add_effect("transform")
        self.window._playhead_ms = 500
        self.window.timeline.set_playhead(500)
        self.window.activateWindow()
        self.window.timeline.setFocus()
        self.app.processEvents()
        self.assertTrue(self.window.timeline.hasFocus())
        QTest.keyClick(self.window.timeline, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        self.app.processEvents()
        self.assertEqual(len(self.window.editor.project.clips), 2, "The actual menu Ctrl+B action should split with timeline focus.")
        self.window._playhead_ms = 250
        self.window.timeline.set_playhead(250)
        self.window.timeline.set_selected(clip_id)
        before = self.window.editor.project.to_dict()
        self.window.left_tabs.setCurrentIndex(0)
        self.window.media_search.setFocus()
        self.window.media_search.setText("editable")
        self.window.media_search.selectAll()
        self.app.processEvents()
        QTest.keyClick(self.window.media_search, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(self.window.media_search, Qt.Key.Key_Delete)
        QTest.keyClicks(self.window.media_search, "jkl")
        self.app.processEvents()
        self.assertEqual(self.window.media_search.text(), "jkl")
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertFalse(self.window.shuttle_timer.isActive())
        self.assertEqual(self.window._shuttle_rate, 0)
        self.window.left_tabs.setCurrentIndex(1)
        field = self.window.effects_panel.fields["rotation"]
        field.setFocus()
        self.app.processEvents()
        QTest.keyClick(field, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(field, Qt.Key.Key_Delete)
        QTest.keyClicks(field, "jkl")
        self.app.processEvents()
        self.assertEqual(self.window.editor.project.to_dict(), before)
        self.assertFalse(self.window.shuttle_timer.isActive())
        self.assertEqual(self.window._shuttle_rate, 0)
        self.window._error.assert_not_called()


if __name__ == "__main__":
    unittest.main()
