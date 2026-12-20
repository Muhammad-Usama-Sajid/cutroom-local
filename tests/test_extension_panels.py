"""Extension API v2 in the window (order of work step 11, docs/EXTENSION_API_V2.md section 3): the panel-demo
example installs, its docked panel has a Window menu toggle with a command id (the coverage test's rule), its
button runs one command as one undo step with the source extension:<id>, its background job reports on the UI
thread, media import goes through the app's import with the content policy, the install and Manage Extensions
texts list every permission with its description, an incompatible version is refused, and removal is clean. API
v2.2 (step 13): the publishing calls served by the window from an extension's job, through Export Media's own
export work."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton

from extensions import PERMISSIONS, ExtensionError, permission_lines

EXAMPLES = Path(__file__).resolve().parents[1] / "extensions_examples"
PANEL_DEMO = EXAMPLES / "panel-demo"
DOCK = "ext_panel-demo_demo"
HUB = '''API = None


def mark(editor, position_ms):
    return editor.add_marker(position_ms, "Hub")


def activate(api):
    global API
    API = api
    api.register_command({"id": "hub.mark", "title": "Hub marker", "description": "Adds a marker named Hub.",
                          "use_when": "Testing.", "params": [{"name": "position_ms", "type": "int"}],
                          "result": "the marker id", "handler": mark,
                          "example": {"args": {"position_ms": 1000}, "expect": "change"}})
'''


class _Score:
    """A scripted content classifier: no model, no explicit material."""

    def __init__(self, value):
        self.value = value

    def score(self, _picture):
        return self.value


def menu_actions(menu_bar):
    def walk(menu):
        for action in menu.actions():
            if action.isSeparator():
                continue
            if action.menu():
                yield from walk(action.menu())
            else:
                yield action
    for top in menu_bar.actions():
        if top.menu():
            yield from walk(top.menu())


class ExtensionPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from main_window import MainWindow
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext-panels-")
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

    def wait_until(self, condition, seconds=10.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(0.02)
        return False

    def window_toggle(self):
        return next((a for a in self.window.window_menu.actions() if a.text() == "Panel Demo"), None)

    def test_panel_demo_installs_with_a_docked_panel_a_command_a_job_and_a_self_check(self):
        window = self.window
        record = window.extensions.install(PANEL_DEMO)
        self.assertEqual(record.error, "", record.error)
        # The panel: a lazy dock, its Window menu toggle carries a command id (every menu action is a command).
        self.assertIn(DOCK, window.workspaces.docks)
        toggle = self.window_toggle()
        self.assertIsNotNone(toggle)
        self.assertEqual(toggle.property("cutroom_command"), "extension:panel-demo:panel:demo")
        self.assertIn(DOCK, window._extension_panel_keys())
        for action in menu_actions(window.menuBar()):
            registered = {command.action for command in window.commands.commands}
            self.assertTrue(action in registered or action.property("cutroom_command"), action.text())
        # Hidden outside Graphics; Graphics tabs it beside the inspector (Reset included).
        self.assertTrue(window.workspaces.dock(DOCK).isHidden(), "Added in the Editing workspace: stays hidden")
        window.switch_workspace("Graphics")
        window.reset_workspace()
        self.app.processEvents()
        self.assertFalse(window.workspaces.dock(DOCK).isHidden())
        # The Extensions menu command shows the panel; the button runs marker.add as ONE undo step.
        window._rebuild_extensions_menu()
        show = next(a for a in window.extensions_menu.actions() if a.text() == "Panel Demo: Show Panel Demo")
        show.trigger()
        self.app.processEvents()
        widget = window.workspaces.built(DOCK)
        self.assertIsNotNone(widget, "Showing built the panel")
        buttons = {b.text(): b for b in widget.findChildren(QPushButton)}
        markers, depth = len(window.editor.project.markers), len(window.editor._undo)
        buttons["Add a Marker at 0"].click()
        self.assertEqual(len(window.editor.project.markers), markers + 1)
        self.assertEqual(len(window.editor._undo), depth + 1, "One undo step")
        self.assertEqual(window.editor.command_history[-1].source, "extension:panel-demo")
        self.assertIn("Added marker", window.statusBar().currentMessage())
        window.editor.undo()
        self.assertEqual(len(window.editor.project.markers), markers)
        # The background job: work on a worker, done on the UI thread (it writes the extension's settings).
        settings = self.root / "appdata" / "extensions-data" / "panel-demo" / "settings.json"
        buttons["Count Clip Time in the Background"].click()
        self.assertTrue(self.wait_until(lambda: settings.is_file() and "last_total_ms" in settings.read_text()))
        self.assertTrue(self.wait_until(lambda: "add up to" in window.statusBar().currentMessage()))
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8"))["last_total_ms"], 0)
        self.assertTrue(self.wait_until(lambda: not window._extension_jobs))
        # The self check the Self-Test will run.
        result = window.extensions.run_self_check("panel-demo")
        self.assertTrue(result["ok"], result)
        # Clean removal: no files, no panel, no menu entries; the project is untouched.
        window.editor.add_marker(2000, "Mine")
        window.extensions.remove("panel-demo")
        self.assertFalse((self.root / "appdata" / "extensions" / "panel-demo").exists())
        self.assertFalse((self.root / "appdata" / "extensions-data" / "panel-demo").exists())
        self.assertNotIn(DOCK, window.workspaces.docks)
        self.assertIsNone(self.window_toggle())
        window._rebuild_extensions_menu()
        self.assertEqual([a.text() for a in window.extensions_menu.actions()], ["Manage Extensions..."])
        self.assertEqual([m.name for m in window.editor.project.markers], ["Mine"])
        self.assertEqual([p.name for p in (self.root / "appdata" / "extensions").iterdir()], ["extensions-state.json"])

    def test_update_replaces_the_extension_and_keeps_its_data(self):
        window = self.window
        window.extensions.install(PANEL_DEMO)
        data = self.root / "appdata" / "extensions-data" / "panel-demo"
        data.mkdir(parents=True, exist_ok=True)
        (data / "settings.json").write_text(json.dumps({"kept": True}), encoding="utf-8")
        newer = self.root / "newer" / "panel-demo"
        shutil.copytree(PANEL_DEMO, newer)
        manifest = json.loads((newer / "extension.json").read_text(encoding="utf-8"))
        manifest["version"] = "9.9.9"
        (newer / "extension.json").write_text(json.dumps(manifest), encoding="utf-8")
        record = window.extensions.install(newer, replace=True)
        self.assertEqual((record.manifest.version, record.error), ("9.9.9", ""))
        self.assertEqual(json.loads((data / "settings.json").read_text(encoding="utf-8")), {"kept": True})
        self.assertIn(DOCK, window.workspaces.docks)
        self.assertEqual(len([a for a in window.window_menu.actions() if a.text() == "Panel Demo"]), 1,
                         "The old version's toggle went with it")

    def test_incompatible_version_is_refused_and_a_stale_install_is_not_started(self):
        from version import APP_VERSION
        window = self.window
        future = self.root / "future" / "panel-demo"
        shutil.copytree(PANEL_DEMO, future)
        manifest = json.loads((future / "extension.json").read_text(encoding="utf-8"))
        manifest["cutroom_versions"] = ">=99.0"
        (future / "extension.json").write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ExtensionError) as refused:
            window.extensions.install(future)
        self.assertEqual(str(refused.exception), f"Panel Demo 1.0.0 needs Cutroom 99.0 or newer, this is {APP_VERSION}.")
        self.assertNotIn(DOCK, window.workspaces.docks)
        # Left behind by another version and enabled: a new window does not start it and says why.
        shutil.copytree(future, self.root / "appdata" / "extensions" / "panel-demo")
        (self.root / "appdata" / "extensions" / "extensions-state.json").write_text(json.dumps(
            {"format": "cutroom-local-extensions", "version": 1, "extensions": {"panel-demo": {"enabled": True}}}))
        from main_window import MainWindow
        other = MainWindow(data_dir=self.root / "appdata", offer_recovery=False)
        try:
            record = other.extensions.records["panel-demo"]
            self.assertIn("needs Cutroom 99.0 or newer", record.error)
            self.assertNotIn(DOCK, other.workspaces.docks)
            self.assertIn("needs Cutroom 99.0 or newer", other.statusBar().currentMessage())
        finally:
            other.live_preview.stop()
            other.editor.mark_saved()
            other.close()
            other.deleteLater()
            self.app.processEvents()

    def test_manage_extensions_lists_every_permission_with_its_description(self):
        window = self.window
        window.extensions.install(PANEL_DEMO)
        with patch.object(QDialog, "exec", return_value=0):
            window.manage_extensions()
        dialog = window._extensions_dialog
        details = next(label.text() for label in dialog.findChildren(QLabel) if "Permissions:" in label.text())
        for permission in ("commands", "read_project", "edit_project", "panel", "background_jobs"):
            self.assertIn(f"- {permission}: {PERMISSIONS[permission]}", details)
        self.assertIn(f"Needs Cutroom 0.5.0 to 0.x", details)
        self.assertEqual(permission_lines(["network"]), [f"network: {PERMISSIONS['network']}"])

    def test_import_media_goes_through_the_app_import_and_the_content_policy(self):
        from content_policy import Verdict
        window = self.window
        picture = self.root / "pic.png"
        image = QImage(64, 36, QImage.Format.Format_RGB32)
        image.fill(QColor("#2040a0"))
        image.save(str(picture))
        folder = self.root / "pkg" / "importer"
        folder.mkdir(parents=True)
        (folder / "extension.json").write_text(json.dumps({
            "id": "importer", "name": "Importer", "version": "1", "api_version": 2, "cutroom_versions": ">=0.1",
            "entry": "main.py", "permissions": ["media_import", "read_project"]}), encoding="utf-8")
        (folder / "main.py").write_text("API = None\n\ndef activate(api):\n    global API\n    API = api\n", encoding="utf-8")
        api = window.extensions.install(folder).module.API
        verdicts = {"status": "ok"}
        with patch.object(window.content_policy, "check_file",
                          side_effect=lambda path, **kw: Verdict(verdicts["status"], 0.0)):
            ids = api.import_media([picture])
            self.assertEqual(len(ids), 1)
            self.assertEqual([s.id for s in window.editor.project.sources], ids)
            self.assertEqual(api.import_media([str(picture)]), ids, "A file already imported gives its id")
            blocked = self.root / "blocked.png"
            image.save(str(blocked))
            verdicts["status"] = "blocked"
            with self.assertRaises(ExtensionError) as refused:
                api.import_media([blocked])
        self.assertIn("content policy", str(refused.exception))
        self.assertEqual(len(window.editor.project.sources), 1, "The blocked file is not in the project")
        with self.assertRaises(ExtensionError):
            api.import_media([self.root / "missing.png"])

    def test_the_window_serves_the_playhead_check_media_the_asset_library_and_extension_commands(self):
        """API v2.1 (step 12) in the window: the playhead, the content policy's check, the app's asset library
        and an extension command run through the window's command path as one undo step."""
        import command_layer
        from content_policy import Verdict
        from project import Editor, Source
        window = self.window
        picture = self.root / "card.png"
        image = QImage(64, 36, QImage.Format.Format_RGB32)
        image.fill(QColor("#a04020"))
        image.save(str(picture))
        folder = self.root / "pkg" / "hub"
        folder.mkdir(parents=True)
        (folder / "extension.json").write_text(json.dumps({
            "id": "hub", "name": "Hub", "version": "1", "api_version": 2, "cutroom_versions": ">=0.1",
            "entry": "main.py", "permissions": ["read_project", "edit_project", "media_import", "asset_library",
                                                 "command_layer", "network"]}), encoding="utf-8")
        (folder / "main.py").write_text(HUB, encoding="utf-8")
        record = window.extensions.install(folder)
        self.assertEqual(record.error, "", record.error)
        api = record.module.API
        window.editor.add_source(Source(id="s1", path=str(self.root / "x.mp4"), name="x", media_type="Video",
                                        duration_ms=60000, has_video=True, has_audio=False, width=320, height=180,
                                        fps=30))
        track = next(t.id for t in window.editor.project.tracks if t.kind == "Video")
        window.editor.add_clip("s1", track, 0, 0, 12000)
        window._refresh()
        self.assertEqual(api.playhead_ms, 0)
        window._seek_timeline(2500)
        self.assertEqual(api.playhead_ms, 2500)
        with patch.object(window.content_policy, "check_file", side_effect=lambda path, **kw: Verdict("held", 0.7)):
            self.assertEqual(api.check_media(picture), {"status": "held", "score": 0.7})
        asset = api.asset_library.add(picture, "image", name="Card", provenance={"license": "CC0", "use": "commercial"})
        self.assertEqual(api.asset_library.path(asset["id"]).parent, self.root / "appdata" / "library" / "images")
        self.assertEqual(window.asset_library().get(asset["id"])["provenance"]["use"], "commercial")
        markers, depth = len(window.editor.project.markers), len(window.editor._undo)
        api.run_command("hub.mark", {"position_ms": 1000})
        self.assertEqual((len(window.editor.project.markers), len(window.editor._undo)), (markers + 1, depth + 1))
        self.assertEqual((window.editor.command_history[-1].id, window.editor.command_history[-1].source),
                         ("hub.mark", "extension:hub"))
        with patch.object(QDialog, "exec", return_value=0):
            window.manage_extensions()
        details = next(label.text() for label in window._extensions_dialog.findChildren(QLabel)
                       if "Permissions:" in label.text() and "command_layer" in label.text())
        for permission in ("command_layer", "asset_library"):
            self.assertIn(f"- {permission}: {PERMISSIONS[permission]}", details)
        window.extensions.remove("hub")
        self.assertNotIn("hub.mark", command_layer.REGISTRY)
        self.assertFalse(hasattr(Editor, "ext_hub_mark"))
        self.assertEqual(len(window.editor.project.markers), markers + 1, "Removal leaves the project as it is")

    def publisher(self):
        """A v2.2 extension declaring what the Publishing extension declares; its api object."""
        folder = self.root / "pkg" / "publisher"
        folder.mkdir(parents=True)
        (folder / "extension.json").write_text(json.dumps({
            "id": "publisher", "name": "Publisher", "version": "1", "api_version": 2, "cutroom_versions": ">=0.1",
            "entry": "main.py", "permissions": ["read_project", "render", "network", "publishing",
                                                 "background_jobs"]}), encoding="utf-8")
        (folder / "main.py").write_text("API = None\n\ndef activate(api):\n    global API\n    API = api\n",
                                        encoding="utf-8")
        record = self.window.extensions.install(folder)
        self.assertEqual(record.error, "", record.error)
        return record.module.API

    def small_timeline(self):
        """64 x 36 at 30 fps, one red second, a caption with a known misspelling, a marker; Vidu knows the
        spelling (this window's own data folder)."""
        from effects import Graphic
        editor = self.window.editor
        editor.set_sequence_settings(width=64, height=36, fps=30)
        editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=64, height=36, color="#ff0000"),
                           "v1", 0, 1000, "Red")
        captions = editor.add_track("Video")
        editor.rename_track(captions, "Captions")
        editor.add_graphic(Graphic(kind="text", text="Hello Jinah"), captions, 0, 1000, "Caption")
        editor.add_marker(500, "Middle")
        self.window.vidu.data.memory.remember_spelling("Jinah", "Jinnah")
        self.window.content_policy.classifier = _Score(0.01)  # Scripted: no model, no explicit material.
        self.window._refresh()

    def test_the_window_serves_the_publishing_calls_from_an_extension_job(self):
        """API v2.2 (step 13): the permission on the install and Manage Extensions screens; every publishing call
        made from the extension's background job (a worker thread: the window reads its project on its own thread)
        - markers, shape, captions, spelling flags from Vidu's memory, transcript, a frame, and the export through
        Export Media's work with its final content check; refusals as sentences; open_url to the owner's browser."""
        import threading
        import main_window
        from media_engine import probe_media
        from project import Source
        window = self.window
        api = self.publisher()
        with self.assertRaisesRegex(ExtensionError, "Add timeline clips before exporting"):
            api.export({}, self.root / "empty.mp4")
        with self.assertRaisesRegex(ExtensionError, "Add timeline clips before taking a frame"):
            api.frame(0, self.root / "empty.png")
        self.small_timeline()
        with patch.object(QDialog, "exec", return_value=0):
            window.manage_extensions()
        details = next(label.text() for label in window._extensions_dialog.findChildren(QLabel)
                       if "Permissions:" in label.text())
        self.assertIn(f"- publishing: {PERMISSIONS['publishing']}", details)
        asked = []

        def question(*args, **_options):
            asked.append(args[2])
            return main_window.QMessageBox.StandardButton.No
        install = next(b for b in window._extensions_dialog.findChildren(QPushButton)
                       if b.text() == "Install from Folder...")
        with patch("main_window.QFileDialog.getExistingDirectory", return_value=str(self.root / "pkg" / "publisher")), \
                patch("main_window.QMessageBox.question", side_effect=question):
            install.click()
        self.assertTrue(asked and f"- publishing: {PERMISSIONS['publishing']}" in asked[0], asked)
        results, done, failures = {}, [], []

        def work(cancel, progress):
            results["worker"] = threading.current_thread() is not threading.main_thread()
            progress("Reading the project")  # Words go to the status bar (a Signal(int) dropped them before).
            results["markers"] = api.markers()
            results["sequence"] = api.sequence()
            results["captions"] = api.caption_texts()
            results["flags"] = api.spelling_flags([cue["text"] for cue in results["captions"]])
            results["transcript"] = api.transcript()
            results["frame"] = api.frame(250, api.data_dir / "thumb.png", height=36)
            return api.export({"width": 64, "height": 36}, api.data_dir / "video.mp4", progress, cancel)
        shown = []
        window.statusBar().messageChanged.connect(shown.append)
        api.run_job(work, done.append, failures.append, label="Publishing")
        self.assertTrue(self.wait_until(lambda: done or failures, 90), "The job finished")
        self.assertEqual(failures, [])
        self.assertTrue(results["worker"], "The calls ran on the job's thread")
        self.assertTrue(any("Publishing: Reading the project" in text for text in shown), shown)
        self.assertEqual(results["markers"], [{"position_ms": 500, "name": "Middle", "color": "purple",
                                               "duration_ms": 0, "comment": ""}])
        self.assertEqual(results["sequence"], {"name": "Sequence 1", "width": 64, "height": 36, "fps": 30.0,
                                               "duration_ms": 1000, "in_ms": 0, "out_ms": 1000})
        self.assertEqual(results["captions"], [{"start_ms": 0, "end_ms": 1000, "text": "Hello Jinah"}])
        self.assertEqual(results["flags"], [{"text": "Hello Jinah", "wrong": "Jinah", "right": "Jinnah"}])
        self.assertEqual(results["transcript"], "")
        self.assertGreater(QImage(str(results["frame"])).pixelColor(32, 18).red(), 200)
        self.assertEqual(done, [api.data_dir / "video.mp4"])
        probe = probe_media(done[0])
        self.assertEqual((probe.width, probe.height), (64, 36))
        self.assertIsNone(window.job, "Export Media's own job slot stays free")
        self.assertTrue(self.wait_until(lambda: not window._extension_jobs))
        # The final content check refuses a blocked export with the policy's sentence; the file is removed.
        window.content_policy.classifier.value = 0.99
        blocked = api.data_dir / "blocked.mp4"
        with self.assertRaisesRegex(ExtensionError, "content check found nude or sexually explicit content"):
            api.export({"width": 64, "height": 36}, blocked)
        self.assertFalse(blocked.exists())
        # Never over a source or the project file.
        window.editor.add_source(Source(id="talk", path=str(self.root / "talk.mp4"), name="talk.mp4",
                                        media_type="Video", duration_ms=1000, has_video=True, has_audio=False,
                                        width=64, height=36, fps=30))
        with self.assertRaisesRegex(ExtensionError, "replace a source"):
            api.export({}, self.root / "talk.mp4")
        # A cancel while the job waits for the window's thread (busy here: no events) stops the wait at once.
        cancelled = threading.Event()
        cancelled.set()
        failures.clear()
        api.run_job(lambda cancel, progress: api.export({}, api.data_dir / "c.mp4", None, cancelled),
                    done.append, failures.append)
        time.sleep(0.5)
        self.assertTrue(self.wait_until(lambda: failures, 30))
        self.assertEqual(failures, ["Operation cancelled."], "Stopped while waiting, before any render")
        self.assertFalse((api.data_dir / "c.mp4").exists())
        # open_url: the owner's browser through Qt (recorded here, never opened), http(s) only.
        opened = []
        with patch.object(main_window.QDesktopServices, "openUrl",
                          side_effect=lambda url: opened.append(url.toString()) or True):
            api.open_url("https://www.tiktok.com/v2/auth/authorize/?client_key=x")
            with self.assertRaises(ExtensionError):
                api.open_url("file:///C:/Windows/notepad.exe")
        self.assertEqual(opened, ["https://www.tiktok.com/v2/auth/authorize/?client_key=x"])
        with patch.object(main_window.QDesktopServices, "openUrl", return_value=False):
            with self.assertRaisesRegex(ExtensionError, "could not open"):
                api.open_url("https://example.com/")

    def test_export_media_and_api_export_run_the_same_export_work(self):
        """The factoring: Export Media's job and api.export hand render_project the same options for the same
        settings (only the output and the job's cancel / progress differ)."""
        import main_window
        from content_policy import Verdict
        window = self.window
        self.small_timeline()
        api = self.publisher()
        calls = []

        def fake_render(snapshot, destination, **options):
            calls.append((snapshot.fps, {key: value for key, value in options.items()
                                         if key not in ("cancel_event", "progress")}))
            return destination
        with patch.object(main_window, "render_project", side_effect=fake_render), \
                patch.object(window.content_policy, "check_file", return_value=Verdict("ok", 0.0)):
            window._start_job = lambda work, done, label, kind: done(work(None, None))
            window._export_encoder = lambda cancel: None
            window._export_settings = {"path": str(self.root / "media.mp4"), "quality": "Small File", "width": 64,
                                       "height": 36, "fps": 30, "overwrite": False, "range": "all", "codec": "h264",
                                       "reference": False, "watermark": False}
            window._last_export = (window._export_snapshot(window._export_settings), self.root / "media.mp4", False)
            window._render_export()
            api.export({"width": 64, "height": 36, "quality": "Small File", "fps": 30}, self.root / "api.mp4")
            window.editor.set_timeline_range(200, 700)
            window._export_settings.update(range="in-out", reference=True, codec="hevc")
            window._last_export = (window._export_snapshot(window._export_settings), self.root / "media.mp4", False)
            window._render_export()
            api.export({"width": 64, "height": 36, "quality": "Small File", "range": "in-out", "fast": False,
                        "codec": "hevc"}, self.root / "api.mp4")
        self.assertEqual(len(calls), 4)
        self.assertEqual(calls[0], calls[1], "Whole timeline: the same options")
        self.assertEqual(calls[2], calls[3], "In / Out, Reference quality, H.265: the same options")
        self.assertEqual((calls[2][1]["frame_window"], calls[2][1]["fast"], calls[2][1]["video_codec"]),
                         ((6, 21), False, "hevc"))


if __name__ == "__main__":
    unittest.main()


class InstallerCopyPromptTests(unittest.TestCase):
    """An extension that an installer copied beside Cutroom is offered once at start-up, with its permissions; Yes
    switches it on (its panel appears), No keeps it off, and the answer is not asked again."""

    def test_the_window_asks_once_about_an_installer_copied_extension(self):
        import shutil
        from unittest import mock
        import main_window
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix="cutroom-ext-prompt-") as folder:
            data = Path(folder) / "data"
            shutil.copytree(Path(__file__).resolve().parents[1] / "extensions_examples" / "panel-demo",
                            data / "extensions" / "panel-demo")
            asked = []

            def yes(parent, title, text, *args, **kwargs):
                asked.append(text)
                return QMessageBox.StandardButton.Yes
            with mock.patch.object(main_window.QMessageBox, "question", staticmethod(yes)):
                window = main_window.MainWindow(data_dir=data, offer_recovery=False)
                try:
                    app.processEvents()
                    self.assertEqual(len(asked), 1)
                    self.assertIn("Panel Demo", asked[0])
                    self.assertIn("It asks for:", asked[0])
                    self.assertTrue(window.extensions.records["panel-demo"].enabled)
                    self.assertTrue(any(key.startswith("ext_panel-demo") for key in window.workspaces.docks),
                                    "Switched on: its panel exists")
                finally:
                    window.editor.mark_saved()
                    window.close()
                    window.deleteLater()
                    app.processEvents()
            with mock.patch.object(main_window.QMessageBox, "question",
                                   staticmethod(lambda *a, **k: self.fail("Asked again"))):
                window = main_window.MainWindow(data_dir=data, offer_recovery=False)
                try:
                    app.processEvents()
                    self.assertTrue(window.extensions.records["panel-demo"].enabled)
                finally:
                    window.editor.mark_saved()
                    window.close()
                    window.deleteLater()
                    app.processEvents()
