"""Clip enable/disable and multicam Cut to Angle: disabled clips are not rendered (picture or
sound) but keep the timeline length; interchange exports mark/skip them; angle cuts split and
enable one angle per section, picture-only keeps sound elsewhere; one undo; window actions."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog

import media_engine as engine
from edl import project_to_edl
from otio_export import project_to_otio
from project import Clip, Editor, Project, Track
from stems import stem_tracks
from xml_export import project_to_xml


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class ClipEnableMulticamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.directory = tempfile.TemporaryDirectory(prefix="cutroom-enable-")
        cls.root = Path(cls.directory.name)
        for name, color, tone in (("red", "red", 300), ("blue", "blue", 600)):
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=32x18:r=30:d=4",
                            "-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration=4",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.root / f"{name}.mp4")],
                           check=True, capture_output=True, timeout=60, **engine._process_options())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def editor(self):
        project = Project.new()
        project.width, project.height, project.fps = 32, 18, 30
        project.sources = [engine.probe_media(self.root / "red.mp4"), engine.probe_media(self.root / "blue.mp4")]
        project.clips = [Clip("A", project.sources[0].id, "v1", 0, 0, 3000),
                         Clip("B", project.sources[1].id, "v2", 0, 0, 3000)]
        return Editor(project)

    def color(self, project, at):
        return QImage(str(engine.render_frame(project, at, self.root / f"e{os.urandom(4).hex()}.png"))).pixelColor(16, 9)

    def test_disabled_clip_is_not_rendered_but_keeps_length(self):
        editor = self.editor()
        self.assertGreater(self.color(editor.project, 1000).blue(), 200, "Top angle shows")
        depth = len(editor._undo)
        editor.set_clips_enabled(["B"], False)
        self.assertEqual(len(editor._undo), depth + 1)
        self.assertGreater(self.color(editor.project, 1000).red(), 200, "Disabled top clip is not shown")
        audio_graph = engine._build_graph(editor.project, 32, 18, include_video=False)[1]
        self.assertEqual(audio_graph.count("adelay="), 1, "Disabled clip is not heard either")
        editor.project.clips[0].duration_ms = 2000
        output = engine.render_project(editor.project, self.root / "len.mp4")
        duration = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                         str(output)], check=True, capture_output=True, text=True, timeout=60,
                                        **engine._process_options()).stdout)
        self.assertAlmostEqual(duration, 3.0, delta=0.06, msg="A disabled clip at the end keeps the timeline length")
        self.assertEqual([t.id for t in stem_tracks(editor.project)], ["v1"])
        self.assertIn("disabled clips", project_to_edl(editor.project)[1])
        otio = json.loads(project_to_otio(editor.project)[0])
        flags = {c["name"]: c["enabled"] for t in otio["tracks"]["children"] for c in t["children"] if c["OTIO_SCHEMA"] == "Clip.1"}
        self.assertEqual(flags[editor.project.sources[1].name], False)
        xml = ET.fromstring(project_to_xml(editor.project)[0].split("\n", 2)[2])
        self.assertIn("FALSE", [e.text for e in xml.iter("enabled")])
        reopened = Project.from_dict(editor.project.to_dict())
        self.assertFalse(reopened.clip("B").enabled)
        legacy = editor.project.to_dict()
        for record in legacy["clips"]:
            record.pop("enabled")
        self.assertTrue(Project.from_dict(legacy).clip("B").enabled, "Older projects load enabled")
        group = editor.create_layer_group("G", ["A"])
        with self.assertRaises(ValueError):
            editor.set_clips_enabled([group], False)

    def test_cut_to_angle_sections_and_picture_only(self):
        editor = self.editor()
        editor.project.tracks.append(Track("a-master", "Master", "Audio"))
        pieces = editor.cut_to_angle("v1", 1000)
        self.assertEqual(len(pieces), 2)
        self.assertGreater(self.color(editor.project, 500).blue(), 200, "Before the cut: top angle (blue)")
        self.assertGreater(self.color(editor.project, 1500).red(), 200, "After the cut: angle V1 (red)")
        depth = len(editor._undo)
        later = editor.cut_to_angle("v2", 2000, picture_only=True)
        self.assertEqual(len(editor._undo), depth + 1)
        self.assertGreater(self.color(editor.project, 2500).blue(), 200)
        self.assertGreater(self.color(editor.project, 1500).red(), 200, "Earlier section unchanged")
        self.assertTrue(all(not editor.project.clip(p).sound for p in later), "Picture only: angle sound off")
        editor.undo()
        self.assertGreater(self.color(editor.project, 2500).red(), 200)
        with self.assertRaises(ValueError):
            editor.cut_to_angle("a1", 1500)
        solo = Editor(Project.from_dict(editor.project.to_dict()))
        solo.project.clips = [c for c in solo.project.clips if c.track_id == "v1"]
        with self.assertRaises(ValueError):
            solo.cut_to_angle("v1", 2500)

    def test_window_actions(self):
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        original = QDialog.exec
        try:
            window.editor.project = self.editor().project
            shortcuts = {a.text(): a.shortcut().toString() for a in window.findChildren(main_window.QAction)}
            self.assertEqual(shortcuts["Enable / Disable Clip"], "Shift+E")
            window._selected_clip = lambda: window.editor.project.clip("B")
            window.toggle_selected_enabled()
            self.assertFalse(window.editor.project.clip("B").enabled)
            window.toggle_selected_enabled()
            self.assertTrue(window.editor.project.clip("B").enabled)
            window._playhead_ms = 1000

            def pick_v1(dialog):
                _dialog, choice, picture_only = window._angle_dialog
                choice.setCurrentIndex(0)
                picture_only.setChecked(True)
                return QDialog.DialogCode.Accepted
            QDialog.exec = pick_v1
            window.cut_to_angle_dialog()
            after = [c for c in window.editor.project.clips if c.start_ms == 1000]
            self.assertEqual({(c.track_id, c.enabled, c.sound) for c in after}, {("v1", True, False), ("v2", False, False)})
        finally:
            QDialog.exec = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_angle_preview_renders_each_angle_and_cuts(self):
        from shot_match import angle_frames
        editor = self.editor()
        editor.set_clips_enabled(["B"], False)  # Even a disabled angle is previewed.
        frames = angle_frames(editor.project, 1000, self.root)
        self.assertEqual([t for t, _p in frames], ["v1", "v2"])
        colours = [QImage(path).pixelColor(16, 9) for _t, path in frames]
        self.assertGreater(colours[0].red(), 200)
        self.assertGreater(colours[1].blue(), 200)
        import main_window
        window = main_window.MainWindow(data_dir=self.root / "appdata2", offer_recovery=False)
        original = QDialog.exec
        try:
            window.editor.project = self.editor().project
            window._playhead_ms = 1000
            window._start_job = lambda work, done, label, kind: done(work(None, None))

            def click_v1(dialog):
                if dialog is window._angles_dialog:
                    next(b for b in dialog.findChildren(main_window.QPushButton) if b.text() == "Cut to V1").click()
                return QDialog.DialogCode.Accepted
            QDialog.exec = click_v1
            window.show_angles_dialog()
            self.assertEqual({(c.track_id, c.enabled) for c in window.editor.project.clips if c.start_ms == 1000},
                             {("v1", True), ("v2", False)})
        finally:
            QDialog.exec = original
            window.live_preview.stop()
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
