"""Collect Project: complete portable copy, originals untouched, safe failure."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from collect import collect_project
from effects import new_effect
import media_engine as engine
from project import Clip, Editor, Project
from project_store import load_project


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg needed")
class CollectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-collect-")
        self.root = Path(self.temporary.name)
        self.files = []
        for folder, name, color in (("cam A", "clip.mp4", "red"), ("cam B", "clip.mp4", "blue"), ("ü folder", "سلام.mp4", "green")):
            (self.root / folder).mkdir()
            path = self.root / folder / name
            subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s=64x36:r=30:d=1",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True,
                           timeout=60, **engine._process_options())
            self.files.append(path)
        self.lut = self.root / "look.cube"
        self.lut.write_text("LUT_3D_SIZE 2\n" + "\n".join(f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)) + "\n")
        project = Project.new("Trip")
        project.width, project.height = 64, 36
        editor = Editor(project)
        for path in self.files:
            editor.add_source(engine.probe_media(path))
        track = next(t.id for t in editor.project.tracks if t.kind == "Video")
        ids = [editor.add_clip(source.id, track, index * 1000, 0, 1000) for index, source in enumerate(editor.project.sources)]
        effect = editor.add_effect(ids[0], "lut")
        editor.update_effect(ids[0], effect, {"path": str(self.lut)})
        editor.nest_layers("Nested", [ids[2]])  # Third file now lives inside a composition.
        self.project = editor.project
        self.before = {str(path): digest(path) for path in [*self.files, self.lut]}
        self.out = self.root / "out"
        self.out.mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def test_collect_copies_everything_and_relinks_including_nested_and_luts(self):
        result = collect_project(self.project, self.out, "Trip collected")
        folder = self.out / "Trip collected"
        self.assertEqual(result, folder / "Trip collected.cutroom.json")
        names = sorted(p.name for p in (folder / "Media").iterdir())
        self.assertEqual(names, sorted(["clip.mp4", "clip (2).mp4", "سلام.mp4"]))
        self.assertEqual([p.name for p in (folder / "LUTs").iterdir()], ["look.cube"])
        collected = load_project(result)
        from composition_data import iter_sources
        paths = [Path(s.path) for s in iter_sources(collected) if s.media_type != "Graphic" and s.path]
        # The nested file is referenced by its bin entry AND inside the composition.
        self.assertEqual(len(paths), 4)
        self.assertEqual(len(set(paths)), 3)
        self.assertTrue(all(folder in p.parents for p in paths), paths)
        self.assertEqual({digest(p) for p in paths}, {self.before[str(f)] for f in self.files})
        lut_paths = [e.params["path"] for c in collected.clips for e in c.effects if e.kind == "lut"]
        self.assertEqual([Path(p).parent for p in lut_paths], [folder / "LUTs"])
        self.assertEqual({str(p): digest(p) for p in [*self.files, self.lut]}, self.before, "Originals untouched")
        self.assertEqual([p for p in self.out.iterdir() if p.name.startswith(".")], [])

    def test_existing_destination_is_refused_and_cancel_leaves_nothing(self):
        (self.out / "Taken").mkdir()
        with self.assertRaisesRegex(ValueError, "already exists"):
            collect_project(self.project, self.out, "Taken")
        cancel = threading.Event()
        with self.assertRaises(engine.RenderCancelled):
            collect_project(self.project, self.out, "Cancelled", cancel_event=cancel,
                            progress=lambda value: cancel.set() if value > 0 else None)
        self.assertFalse((self.out / "Cancelled").exists())
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["Taken"], "No partial folder remains")
        self.assertEqual({str(p): digest(p) for p in [*self.files, self.lut]}, self.before)

    def test_archive_restores_on_another_folder_with_relative_paths(self):
        import json
        import zipfile
        from collect import archive_project, restore_archive
        archive = archive_project(self.project, self.out / "Trip.zip")
        self.assertTrue(archive.is_file())
        self.assertEqual([p.name for p in self.out.iterdir()], ["Trip.zip"], "No scratch folder remains")
        with self.assertRaisesRegex(ValueError, "already exists"):
            archive_project(self.project, self.out / "Trip.zip")
        elsewhere = self.root / "other pc"
        elsewhere.mkdir()
        project_file = restore_archive(archive, elsewhere)
        folder = elsewhere / "Trip"
        self.assertEqual(project_file, folder / "Trip.cutroom.json")
        raw = json.loads(project_file.read_text(encoding="utf-8"))
        self.assertTrue(all(not Path(s["path"]).is_absolute() for s in raw["sources"] if s.get("path")),
                        "Stored paths are relative to the project file")
        restored = load_project(project_file)
        from composition_data import iter_sources
        paths = [Path(s.path) for s in iter_sources(restored) if s.media_type != "Graphic" and s.path]
        self.assertEqual(len(paths), 4)
        self.assertTrue(all(folder in p.parents and p.is_file() for p in paths), paths)
        self.assertEqual({digest(p) for p in paths}, {self.before[str(f)] for f in self.files})
        lut_paths = [Path(e.params["path"]) for c in restored.clips for e in c.effects if e.kind == "lut"]
        self.assertEqual([p.parent for p in lut_paths], [folder / "LUTs"])
        self.assertTrue(lut_paths[0].is_file())
        with self.assertRaisesRegex(ValueError, "already exists"):
            restore_archive(archive, elsewhere)
        evil = self.out / "evil.zip"
        with zipfile.ZipFile(evil, "w") as bad:
            bad.writestr("Trip2/Trip2.cutroom.json", "{}")
            bad.writestr("Trip2/../../escaped.txt", "x")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            restore_archive(evil, elsewhere)
        self.assertFalse((self.root / "escaped.txt").exists())
        self.assertEqual(sorted(p.name for p in elsewhere.iterdir()), ["Trip"], "Nothing partial left behind")
        self.assertEqual({str(p): digest(p) for p in [*self.files, self.lut]}, self.before, "Originals untouched")

    def test_file_menu_has_collect_project(self):
        from main_window import MainWindow
        window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            texts = [a.text() for a in window.menuBar().actions()[0].menu().actions()]
            self.assertIn("Collect Project...", texts)
            self.assertIn("Archive Project (.zip)...", texts)
            self.assertIn("Restore Project Archive...", texts)
            from collect import archive_project
            archive = archive_project(self.project, self.out / "Window.zip")
            target = self.root / "restored"
            target.mkdir()
            from collect import restore_archive
            window._open_project_path(restore_archive(archive, target))
            self.assertEqual(window.project_path, (target / "Window" / "Window.cutroom.json").resolve())
            self.assertTrue(all(Path(s.path).is_file() for s in window.editor.project.sources if s.media_type != "Graphic"))
        finally:
            window.live_preview.stop()
            window.close()
            window.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
