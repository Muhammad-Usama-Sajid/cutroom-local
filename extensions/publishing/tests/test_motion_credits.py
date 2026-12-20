"""Motion asset credits in the description: the credit of an asset a motion overlay draws (motion_overlay.py) joins
the description's credits, once and word for word; none when Cutroom's data folder is not known. Temporary folders
only; no network."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import motion_assets  # noqa: E402
import motion_overlay  # noqa: E402
from project import Editor, Project  # noqa: E402


def load_module(name: str):
    full = f"cutroom_extension_publishing.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


publishing = load_module("publishing")
CREDIT = "Star icon by Test Maker (Lordicon)"


class FakeView:
    def __init__(self, project, folder, lines=()):
        self._project, self.core_data_dir, self.lines = project, folder, list(lines)

    def project(self):
        return self._project

    def asset_command(self, name, args):
        return list(self.lines) if name == "asset.credits" else None


class MotionCreditTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        self.root = Path(tempfile.mkdtemp(prefix="publishing-motion-credits-"))
        self.data = self.root / "data"
        library = motion_assets.MotionAssets(self.data, http=motion_assets.OfflineHttp())
        star = self.root / "star.svg"
        star.write_bytes(motion_assets.TEST_FILES["cutroom:test-star"])
        record = library.import_by_hand(star, "lordicon", credit=CREDIT)
        motion_overlay.attach(Editor)
        editor = Editor(Project.new("Credits"))
        editor.set_sequence_settings(width=320, height=240, fps=30)
        editor.motion_asset_library = library
        editor.insert_motion_overlay("icon_glow", start_ms=0, duration_ms=1500, asset_id=record["id"])
        self.project = editor.project

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_an_overlays_asset_credit_joins_the_description(self):
        publisher = object.__new__(publishing.Publisher)
        lines = publisher.credits_lines(view=FakeView(self.project, self.data, ["Photo by G (Pexels)", CREDIT]))
        self.assertEqual(lines, ["Photo by G (Pexels)", CREDIT], "Each credit once")
        lines = publisher.credits_lines(view=FakeView(self.project, self.data))
        self.assertEqual(lines, [CREDIT])
        description = publishing.final_description({"description": "About the video.", "credits": lines})
        self.assertIn(f"Credits:\n{CREDIT}", description)

    def test_no_data_folder_no_motion_credits(self):
        publisher = object.__new__(publishing.Publisher)
        self.assertEqual(publisher.credits_lines(view=FakeView(self.project, None, ["Photo by G"])), ["Photo by G"])


if __name__ == "__main__":
    unittest.main()
