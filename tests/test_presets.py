"""Local title/effect preset library: data layer and cross-project UI reuse."""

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
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from effects import EFFECT_SPECS, Graphic
from main_window import MainWindow
from preset_store import PresetStore
from project import Editor, Project


class PresetDataTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_presets_")
        self.store = PresetStore(Path(self.temporary.name) / "presets")

    def tearDown(self):
        self.temporary.cleanup()

    def test_title_and_effect_roundtrip(self):
        graphic = Graphic(kind="text", text="Lower Third", background="#112244")
        title_id = self.store.save_preset("title", "Brand Lower Third", {
            field: value for field, value in {
                "kind": graphic.kind, "text": graphic.text, "x": graphic.x,
                "y": graphic.y, "width": graphic.width, "height": graphic.height,
                "color": graphic.color, "background": graphic.background,
                "font_family": graphic.font_family, "font_size": graphic.font_size,
                "bold": graphic.bold, "alignment": graphic.alignment,
            }.items()
        })
        effect_id = self.store.save_preset("effect", "Punch In", {
            "kind": "transform", "params": {"scale": 1.4},
            "keyframes": {"scale": [{"time_ms": 0, "value": 1.0, "interpolation": "linear"},
                                    {"time_ms": 800, "value": 1.4, "interpolation": "linear"}]},
        })
        titles = self.store.list_presets("title")
        self.assertEqual([p.name for p in titles], ["Brand Lower Third"])
        self.assertEqual(titles[0].payload["text"], "Lower Third")
        self.assertEqual(titles[0].payload["background"], "#112244")
        effects = self.store.list_presets("effect")
        self.assertEqual(effects[0].label, "Punch In (transform effect)")
        loaded = self.store.load_preset(effect_id)
        self.assertEqual(loaded.payload["keyframes"]["scale"][1]["value"], 1.4)
        self.assertEqual(self.store.load_preset(title_id).kind, "title")
        # Same name + kind replaces instead of duplicating.
        self.store.save_preset("title", "Brand Lower Third", {"text": "Second"})
        self.assertEqual(len(self.store.list_presets("title")), 1)
        self.assertEqual(self.store.list_presets("title")[0].payload, {"text": "Second"})
        self.assertTrue(self.store.delete_preset(effect_id))
        self.assertEqual(self.store.list_presets("effect"), [])
        with self.assertRaises(ValueError):
            self.store.delete_preset(effect_id)

    def test_invalid_payloads_are_rejected(self):
        for kind, payload in (
            ("title", {"text": "ok", "font_size": 0}),
            ("title", {"text": "ok", "bigger": 4}),          # unknown key
            ("effect", {"kind": "not-a-kind", "params": {}}),
            ("effect", {"kind": "transform", "params": {"scale": 99}}),
            ("effect", {"kind": "transform", "params": {"bad": 1}}),
            ("effect", {"kind": "color", "params": {"contrast": "high"}}),
        ):
            with self.assertRaises(ValueError, msg=(kind, payload)):
                self.store.save_preset(kind, "X", payload)
        with self.assertRaises(ValueError):
            self.store.save_preset("title", "", {"text": "ok"})
        with self.assertRaises(ValueError):
            self.store.save_preset("marker-kind", "X", {})

    def test_damaged_library_still_lists_what_works(self):
        self.store.save_preset("title", "Good Title", {"text": "ok"})
        data = json.loads(self.store.path.read_text(encoding="utf-8"))
        data["presets"].append({"id": "abc123de", "name": "Broken",
                                "kind": "title", "payload": {"text": "ok", "unknown": 1}})
        data["presets"].append({"unrelated": True})
        self.store.path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual([p.name for p in self.store.list_presets()], ["Good Title"])

    def test_new_projects_and_empty_directories_start_clean(self):
        fresh = PresetStore(Path(self.temporary.name) / "never-written")
        self.assertEqual(fresh.list_presets(), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "Existing FFmpeg and ffprobe are required")
class PresetUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ffmpeg = shutil.which("ffmpeg")
        cls.fixtures = tempfile.TemporaryDirectory(prefix="cutroom_preset_media_")
        cls.tone = Path(cls.fixtures.name) / "tone.mp4"
        subprocess.run(
            [ffmpeg, "-hide_banner", "-loglevel", "error", "-threads", "1",
             "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
             "-c:v", "libx264", "-threads", "1", "-crf", "30", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", str(cls.tone)],
            check=True, capture_output=True, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom_preset_ui_")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window.show()
        self.app.processEvents()
        self.window._error = Mock()
        self.modal_patch = patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok)
        self.modal_patch.start()

    def tearDown(self):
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

    def add_media_clip(self):
        self.window.editor.set_sequence_settings(width=160, height=90, fps=10)
        self.window.import_files([self.tone])
        self.wait_idle()
        self.window.media_table.selectRow(0)
        self.app.processEvents()
        QTest.mouseClick(self.window.add_button, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        clip_id = self.window.editor.project.clips[0].id
        self.window._edit(lambda: self.window.editor.add_effect(clip_id, "transform"))
        effect_id = self.window.editor.project.clip(clip_id).effects[-1].id
        self.window._edit(lambda: self.window.editor.update_effect(
            clip_id, effect_id, {"scale": 2.0},
        ))
        self.window.timeline.set_selected(clip_id)
        self.app.processEvents()
        return clip_id

    def test_save_and_apply_title_preset_across_projects(self):
        # Make the selected clip an editable Graphic.
        graphic = Graphic(kind="text", text="Presets Rock", background="#112244")
        self.window._edit(lambda: self.window.editor.add_graphic(
            graphic, "v1", start_ms=0, name="Preset Title"))
        self.window.timeline.set_selected(
            max(self.window.editor.project.clips, key=lambda c: c.start_ms).id)
        with patch.object(QInputDialog, "getText", return_value=("My Title Mask", True)):
            self.window.save_title_preset()
        saved = self.window.presets.list_presets("title")
        self.assertEqual([p.name for p in saved], ["My Title Mask"])
        self.assertEqual(saved[0].payload["text"], "Presets Rock")

        # A second window acts as a different project sharing the same library.
        second = MainWindow(data_dir=self.root / "appdata-second", offer_recovery=False)
        second.presets = self.window.presets  # app-scoped library, shared in the test
        second.show()
        self.app.processEvents()
        second._error = Mock()
        try:
            self.assertEqual(len(second.editor.project.clips), 0)  # fresh project
            revisions = second.editor.revision
            with patch.object(QInputDialog, "getItem",
                              return_value=("My Title Mask (Title)", True)):
                second._playhead_ms = 0
                second.apply_title_preset()
            self.assertEqual(len(second.editor.project.clips), 1)
            self.assertEqual(second.editor.revision, revisions + 1)
            new_clip = second.editor.project.clips[0]
            source = second.editor.project.source(new_clip.source_id)
            self.assertEqual(source.media_type, "Graphic")
            self.assertEqual(source.graphic.text, "Presets Rock")
            self.assertEqual(source.graphic.background, "#112244")
            self.assertEqual(self.window._error.call_count, 0)
            second._edit(second.editor.undo)
            self.assertEqual(len(second.editor.project.clips), 0)
        finally:
            second.editor.mark_saved()
            second.close()
            second.deleteLater()
            self.app.processEvents()

    def test_save_and_apply_effect_preset(self):
        clip_id = self.add_media_clip()
        with patch.object(QInputDialog, "getText", return_value=("Punch Double", True)):
            self.window.save_effect_preset()
        saved = self.window.presets.list_presets("effect")
        self.assertEqual([p.label for p in saved], ["Punch Double (transform effect)"])
        self.assertEqual(saved[0].payload["params"]["scale"], 2.0)
        # Applying to a fresh Editor reproduces the exact preset on another clip.
        editor = Editor(Project.from_dict(self.window.editor.project.to_dict()))
        target = editor.project.clips[0].id
        for effect in list(editor.project.clip(target).effects):
            editor.remove_effect(target, effect.id)
        payload = saved[0].payload
        editor.apply_effect_preset(target, payload["kind"], payload.get("params", {}),
                                   payload.get("keyframes", {}))
        transform = editor.project.clip(target).effects[-1]
        self.assertEqual(transform.kind, "transform")
        self.assertEqual(transform.params["scale"], 2.0)
        editor.undo()
        self.assertTrue(
            all(effect.kind != "transform" for effect in editor.project.clip(target).effects)
        )

    def test_locked_video_track_rejects_preset_apply_in_ui(self):
        clip_id = self.add_media_clip()
        track_id = self.window.editor.project.clip(clip_id).track_id
        self.window._edit(lambda: self.window.editor.set_track_state(track_id, locked=True))
        with patch.object(QInputDialog, "getText", return_value=("Locked Test", True)):
            self.window.save_effect_preset()  # save must still work: library is not project data
        self.assertEqual(len(self.window.presets.list_presets("effect")), 1)
        revision = self.window.editor.revision
        with patch.object(QInputDialog, "getItem", return_value=("Locked Test (transform effect)", True)):
            self.window.apply_effect_preset()
        self.assertEqual(self.window.editor.revision, revision)
        self.assertEqual(self.window._error.call_count, 1)
        self.assertIn("locked", self.window._error.call_args.args[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
