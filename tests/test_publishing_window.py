"""The Publishing extension in the window (order of work step 13, docs/PUBLISHING.md): installed from its package, its
publish.* commands are the command layer's, its panel docks with a Window menu toggle; on a real timeline a folder
package is prepared, checked (the findings carry their fixes; the content policy is never overridable) and written
- the video exported by the app's own export, the metadata and the description beside it - and an online package
is never uploaded by a command; removal unregisters the commands. No network: the folder platform only."""

import json
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import command_layer
from project import Editor

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "extensions" / "publishing"
DOCK = "ext_publishing_publish"


class PublishingWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-publishing-window-")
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

    def small_timeline(self):
        """The basic fixture with real stand-in media, 320x180 so the export is quick."""
        import self_test
        from command_fixtures import basic
        editor, _refs = basic()
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "selftest-data")
        project = self_test.realize(editor.project, test.media_dir)
        self.window.editor.reset(project, saved=True)
        self.window.editor.set_sequence_settings(width=320, height=180, fps=10)
        self.window._refresh()

    def test_install_commands_panel_folder_package_and_removal(self):
        window = self.window
        record = window.extensions.install(PACKAGE)
        self.assertEqual(record.error, "", record.error)
        self.assertEqual(sorted(record.command_ids),
                         ["publish.check", "publish.list", "publish.prepare", "publish.upload"])
        self.assertIn(DOCK, window.workspaces.docks)
        self.assertIsNotNone(next((a for a in window.window_menu.actions() if a.text() == "Publish"), None))
        self.small_timeline()
        prepared = command_layer.run(window.editor, "publish.prepare",
                                     {"platform": "folder", "title": "A test upload"}, source_name="menu")
        package_id = prepared["package_id"]
        self.assertTrue(package_id)
        findings = command_layer.run(window.editor, "publish.check", {"package_id": package_id}, source_name="menu")
        self.assertTrue(findings and all({"id", "check", "message"} <= set(item) for item in findings), findings)
        for item in findings:
            if item.get("check") in ("policy", "content_policy"):
                self.assertFalse(item.get("overridable"), "The content policy is never overridable")
        blocking = [item["id"] for item in findings if not item.get("ok") and item.get("overridable")]
        # The export is measured during the upload: the stand-in talk is quieter than -14 LUFS, so the first upload
        # is refused with a sentence and the finding is kept with the package; accepting it publishes.
        with self.assertRaisesRegex(ValueError, "LUFS"):
            command_layer.run(window.editor, "publish.upload", {"package_id": package_id, "upload_anyway": blocking},
                              source_name="menu")
        again = command_layer.run(window.editor, "publish.check", {"package_id": package_id}, source_name="menu")
        kept = next(item for item in command_layer.run(window.editor, "publish.list", {}, source_name="menu")
                    if item["id"] == package_id).get("findings") or []
        accepted = sorted({item["id"] for item in list(again) + list(kept)
                           if not item.get("ok") and item.get("overridable")})
        self.assertTrue(any("loud" in item["id"] or item.get("check") == "loudness" for item in list(again) + list(kept)
                            if item["id"] in accepted), accepted)
        result = command_layer.run(window.editor, "publish.upload",
                                   {"package_id": package_id, "upload_anyway": accepted}, source_name="menu")
        folder = Path(result["folder"])
        self.assertTrue(folder.is_dir(), result)
        names = {path.name for path in folder.iterdir()}
        self.assertIn("metadata.json", names)
        self.assertIn("description.txt", names)
        videos = [path for path in folder.iterdir() if path.suffix.lower() in (".mp4", ".mov")]
        self.assertEqual(len(videos), 1, names)
        self.assertGreater(videos[0].stat().st_size, 1000)
        metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata.get("title"), "A test upload")
        listed = command_layer.run(window.editor, "publish.list", {}, source_name="menu")
        self.assertIn(package_id, [item["id"] for item in listed])
        # A command never uploads an online package the owner has not approved in the panel.
        online = command_layer.run(window.editor, "publish.prepare", {"platform": "youtube", "title": "Online"},
                                   source_name="menu")
        with self.assertRaisesRegex(ValueError, "never sends a video you did not approve"):
            command_layer.run(window.editor, "publish.upload", {"package_id": online["package_id"]},
                              source_name="menu")
        methods = [command_layer.get(command_id).method for command_id in record.command_ids]
        window.extensions.remove("publishing")
        for command_id, method in zip(sorted(record.command_ids), methods):
            self.assertNotIn(command_id, command_layer.REGISTRY)
        self.assertFalse(any(hasattr(Editor, method) for method in methods))


if __name__ == "__main__":
    unittest.main()
