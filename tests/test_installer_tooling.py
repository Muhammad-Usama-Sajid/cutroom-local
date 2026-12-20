"""Pieces the installer build relies on, without running PyInstaller here.

- media_engine.discover_tools prefers a bundled ffmpeg folder (CUTROOM_FFMPEG_DIR,
  the frozen app's folder, a checkout's ffmpeg/) over PATH and still falls back to PATH.
- main.py --smoke <file> starts the real window off-screen, writes "ok <version> <tools>"
  and exits 0 (build_installer.py runs the frozen exe the same way).
- The Inno Setup script and build script exist and name the version consistently."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import media_engine as engine
from version import APP_NAME, APP_VERSION

ROOT = Path(__file__).resolve().parent.parent


class InstallerToolingTests(unittest.TestCase):
    def setUp(self):
        self._cache = engine._TOOLS_CACHE
        self._env = os.environ.get("CUTROOM_FFMPEG_DIR")
        engine._TOOLS_CACHE = None

    def tearDown(self):
        engine._TOOLS_CACHE = self._cache
        if self._env is None:
            os.environ.pop("CUTROOM_FFMPEG_DIR", None)
        else:
            os.environ["CUTROOM_FFMPEG_DIR"] = self._env

    def test_bundled_ffmpeg_folder_wins_over_path_and_path_still_works(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-bundled-") as folder:
            suffix = ".exe" if os.name == "nt" else ""
            for name in ("ffmpeg", "ffprobe"):
                (Path(folder) / f"{name}{suffix}").write_bytes(b"placeholder")
            os.environ["CUTROOM_FFMPEG_DIR"] = folder
            ffmpeg, ffprobe = engine.discover_tools()
            self.assertEqual(Path(ffmpeg).parent, Path(folder))
            self.assertEqual(Path(ffprobe).parent, Path(folder))
            self.assertEqual(engine.bundled_tool_dirs()[0], Path(folder))
            engine._TOOLS_CACHE = None
            (Path(folder) / f"ffprobe{suffix}").unlink()  # Half a bundle is ignored.
            if shutil.which("ffmpeg") and shutil.which("ffprobe"):
                ffmpeg, _ = engine.discover_tools()
                self.assertNotEqual(Path(ffmpeg).parent, Path(folder))
            else:
                with self.assertRaises(engine.MediaError):
                    engine.discover_tools()

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg needed")
    def test_smoke_launch_writes_ok_and_exits_cleanly(self):
        with tempfile.TemporaryDirectory(prefix="cutroom-smoke-") as folder:
            marker = Path(folder) / "smoke.txt"
            environment = dict(os.environ, QT_QPA_PLATFORM="offscreen", CUTROOM_DATA_DIR=str(Path(folder) / "data"))
            process = subprocess.run([sys.executable, "-B", str(ROOT / "main.py"), "--smoke", str(marker)],
                                     cwd=ROOT, env=environment, capture_output=True, text=True, timeout=120)
            self.assertEqual(process.returncode, 0, process.stderr[-2000:])
            text = marker.read_text(encoding="utf-8")
            self.assertTrue(text.startswith(f"ok {APP_VERSION} "), text)
            self.assertIn("ffmpeg", text.lower())
            self.assertNotIn("ffmpeg missing", text)

    def test_the_build_leaves_out_every_qt_module_the_code_does_not_import(self):
        """build_installer.QT_USED must hold every PySide6 module the application or its extensions import (else
        the frozen app breaks), and everything else installed is excluded (plan v2, A5)."""
        import ast
        import build_installer
        imported = set()
        for module in list(ROOT.glob("*.py")) + list((ROOT / "extensions").rglob("*.py")) + \
                list((ROOT / "skills").rglob("*.py")):
            relative = module.relative_to(ROOT).as_posix()
            if "/tests/" in f"/{relative}" or relative.startswith(("build/", "dist/")):
                continue
            tree = ast.parse(module.read_text(encoding="utf-8", errors="replace"))
            for node in ast.walk(tree):
                names = [node.module] if isinstance(node, ast.ImportFrom) and node.module else \
                    [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
                for name in names:
                    if name.startswith("PySide6.Qt"):
                        imported.add(name.split(".")[1])
        self.assertTrue({"QtCore", "QtGui", "QtWidgets"} <= imported, imported)
        self.assertEqual(imported - build_installer.QT_USED, set(), "A Qt module the code imports is excluded")
        # A module can also load another one itself (QtMultimedia loads QtNetwork): start a window and look.
        probe = ("import sys; from PySide6.QtWidgets import QApplication; app = QApplication([]); "
                 "import main_window, ui_icons, ui_kit; "
                 "print(' '.join(sorted(m.split('.')[1] for m in sys.modules if m.startswith('PySide6.Qt'))))")
        loaded = subprocess.run([sys.executable, "-B", "-c", probe], cwd=ROOT, capture_output=True, text=True,
                                timeout=120, env=dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        self.assertEqual(loaded.returncode, 0, loaded.stderr[-1500:])
        modules = set(loaded.stdout.split())
        self.assertIn("QtMultimedia", modules)
        self.assertEqual(modules - build_installer.QT_USED, set(), "A Qt module the window loads is excluded")
        excluded = {argument.split(".", 1)[1] for argument in build_installer.qt_excludes()
                    if argument.startswith("PySide6.")}
        self.assertEqual(excluded & build_installer.QT_USED, set())
        for unused in ("QtWebEngineCore", "QtPdf", "QtQml", "QtQuick", "Qt3DCore", "QtCharts", "QtTest",
                       "QtNetworkAuth", "QtDesigner"):
            self.assertIn(unused, excluded)

    def test_build_files_agree_on_the_version(self):
        script = (ROOT / "installer" / "cutroom.iss").read_text(encoding="utf-8")
        self.assertIn("OutputBaseFilename=CutroomLocal-Setup-{#AppVersion}", script)
        self.assertIn('AppName=Cutroom Local', script)
        build = (ROOT / "build_installer.py").read_text(encoding="utf-8")
        self.assertIn("from version import APP_NAME, APP_VERSION", build)
        self.assertEqual(APP_NAME, "Cutroom Local")
        self.assertRegex(APP_VERSION, r"^\d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()
