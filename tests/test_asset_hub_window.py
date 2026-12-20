"""The Asset Hub extension in the window (order of work step 12, docs/ASSET_HUB.md): installed from its package,
its five asset.* commands are the command layer's (asset.search finds a library asset; asset.fetch places it at the
playhead as one undo step), its panel is a docked panel with a Window menu toggle and an Extensions menu entry,
and when the extension is removed its commands and Editor methods go while the finishing templates it saved stay
in the core library."""

import os
from pathlib import Path
import tempfile
import unittest
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import command_layer
from project import Editor

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "extensions" / "asset-hub"
DOCK = "ext_asset-hub_hub"


class AssetHubWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-asset-hub-window-")
        self.root = Path(self.temporary.name)
        self.window = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        self.window.resize(1400, 860)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        window = self.window
        window.live_playback.stop()
        window.live_preview.stop()
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()
        self.temporary.cleanup()

    def test_install_commands_panel_fetch_undo_and_removal(self):
        window = self.window
        self.assertTrue((PACKAGE / "extension.json").is_file(), "The package ships with the app")
        record = window.extensions.install(PACKAGE)
        self.assertEqual(record.error, "", record.error)
        self.assertEqual(sorted(record.command_ids),
                         ["asset.credits", "asset.fetch", "asset.finish", "asset.generate", "asset.search"])
        for command_id in record.command_ids:
            self.assertIn(command_id, command_layer.REGISTRY)
            self.assertTrue(hasattr(Editor, command_layer.get(command_id).method), command_id)
        # The panel: a lazy dock with its Window menu toggle; the Extensions menu shows it.
        self.assertIn(DOCK, window.workspaces.docks)
        toggle = next((a for a in window.window_menu.actions() if a.text() == "Asset Hub"), None)
        self.assertIsNotNone(toggle, "A Window menu toggle for the panel")
        window._rebuild_extensions_menu()
        titles = [a.text() for a in window.extensions_menu.actions() if not a.isSeparator()]
        self.assertIn("Asset Hub: Asset Hub...", titles)
        self.assertIn("Asset Hub: Import From Browser Download...", titles)
        next(a for a in window.extensions_menu.actions() if a.text() == "Asset Hub: Asset Hub...").trigger()
        self.app.processEvents()
        panel = window.workspaces.built(DOCK)
        self.assertIsNotNone(panel, "Showing built the panel")
        self.assertEqual(type(panel).__name__, "AssetHubPanel")
        # The finishing templates went into the core library at activation.
        names = {item["name"] for item in Editor.template_store.list()}
        self.assertTrue({"Asset Hub: Pop-in", "Asset Hub: Ken Burns", "Asset Hub: Icon spin"} <= names, names)
        # A library asset is found by asset.search and placed by asset.fetch - one undo step, through the layer.
        library = window.asset_library()
        asset = library.import_file(PACKAGE / "samples" / "sample-icon.svg", "icon", name="Sample icon",
                                    tags=("sample",), provenance={"source": "Cutroom", "license": "CC0"})
        found = command_layer.run(window.editor, "asset.search", {"query": "sample", "sources": ["library"]},
                                  source_name="menu")
        self.assertTrue(any(item.get("id") == asset["id"] for item in found), found)
        clips, depth = len(window.editor.project.clips), len(window.editor._undo)
        placed = command_layer.run(window.editor, "asset.fetch",
                                   {"source": "library", "id": asset["id"], "to": "timeline"}, source_name="menu")
        self.assertEqual(len(window.editor.project.clips), clips + 1)
        self.assertEqual(len(window.editor._undo), depth + 1, "One undo step")
        self.assertEqual(window.editor.project.clip(placed["clip_id"]).start_ms, window._playhead_ms)
        self.assertEqual(window.editor.command_history[-1].id, "asset.fetch")
        window.editor.undo()
        self.assertEqual(len(window.editor.project.clips), clips)
        # Removal: the commands and their Editor methods go; the templates stay in the library.
        methods = [command_layer.get(command_id).method for command_id in record.command_ids]
        window.extensions.remove("asset-hub")
        for command_id, method in zip(["asset.search", "asset.fetch"], methods):
            self.assertNotIn(command_id, command_layer.REGISTRY)
            self.assertFalse(hasattr(Editor, method), method)
        self.assertNotIn(DOCK, window._extension_panel_keys())
        self.assertTrue({"Asset Hub: Pop-in", "Asset Hub: Ken Burns", "Asset Hub: Icon spin"}
                        <= {item["name"] for item in Editor.template_store.list()})

    def test_the_commands_are_planned_and_checked_like_the_core_s(self):
        """Auto Edit's command list and the Self-Test's command check see the extension's commands."""
        import auto_plan
        from self_test import SelfTest
        window = self.window
        record = window.extensions.install(PACKAGE)
        self.assertEqual(record.error, "", record.error)
        listed = {spec.id for spec in auto_plan.commands_for("documentary")}  # The commands' goal tags.
        self.assertIn("asset.search", listed)
        test = SelfTest(self.root / "reports", data_dir=self.root / "selftest-data")
        test.folder.mkdir(parents=True, exist_ok=True)
        test.pictures.mkdir(exist_ok=True)
        result = test.check_command(command_layer.get("asset.search"))
        self.assertEqual(result.status, "passed", result.error or result.detail)
        window.extensions.remove("asset-hub")


if __name__ == "__main__":
    unittest.main()
