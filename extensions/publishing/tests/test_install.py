"""Install, update and uninstall of the packaged extension through ``extensions.ExtensionManager`` (the test host
pattern of tests/test_extensions.py and extensions/asset-hub/tests/test_install.py), the manifest against
``extensions.Manifest`` and ``extensions.PERMISSIONS`` (the "publishing" permission made real by v2.2), the built
zip, the four publish.* commands on the real command layer with their examples on the registered fixture, and the
install check the Self-Test runs - on a host whose v2.2 services are the window's own (main_window.export_work,
the extensions module's readers), headless.

Until the core has the v2.2 calls (``api.export`` and the rest) the tests that need them skip with a message naming
what is missing; the rest (the manifest's fields, the zip) runs now.
"""

from __future__ import annotations

from copy import deepcopy
import importlib.util
import inspect
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import extensions  # noqa: E402
from extensions import ExtensionError, ExtensionManager  # noqa: E402

VERSION = (PACKAGE_DIR / "VERSION").read_text(encoding="utf-8").strip()
MANIFEST = json.loads((PACKAGE_DIR / "extension.json").read_text(encoding="utf-8"))
COMMANDS = ("publish.prepare", "publish.check", "publish.upload", "publish.list")
V22_NAMES = ("export", "analyze_loudness", "markers", "sequence", "transcript", "caption_texts", "spelling_flags",
             "frame", "open_url")
MISSING_V22 = [name for name in V22_NAMES if not hasattr(extensions.ExtensionAPI, name)]
PUBLISHING_REAL = "reserved" not in extensions.PERMISSIONS.get("publishing", "reserved")
SKIP_V22 = f"waits for the core's Extension API v2.2: {', '.join(MISSING_V22)} missing" if MISSING_V22 else ""
KEEPS_DATA = "keep_data" in inspect.signature(ExtensionManager.remove).parameters


def load_build():
    spec = importlib.util.spec_from_file_location("build_publishing", REPO_ROOT / "build_publishing.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AutoEdit:
    def __init__(self, data_dir: Path):
        from ai_providers import AISettings
        self.settings = AISettings(data_dir)


class _LowScore:
    """A scripted content classifier: every picture is fine (the policy's own tests judge the policy)."""

    def score(self, _picture) -> float:
        return 0.01


class Host:
    """The window as the manager sees it: v1 calls, the v2 / v2.1 services, and the v2.2 publishing services on the
    basic fixture with real stand-in media (Export Media's own export work with the final content check)."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.messages: list[str] = []
        self.panels: list[tuple[str, str, str]] = []
        self.shown: list[tuple[str, str]] = []
        self.jobs: list[str] = []
        self.opened: list[str] = []
        self.exports: list[dict] = []
        self.auto_edit = AutoEdit(self.data_dir)
        from command_fixtures import basic
        from content_policy import ContentPolicy
        self.editor, _refs = basic()
        self.content_policy = ContentPolicy(self.data_dir / "policy", classifier=_LowScore())

    def project_copy(self):
        return deepcopy(self.editor.project)

    def apply_edit(self, operation):
        return True

    def show_status(self, text):
        self.messages.append(text)

    def add_extension_panel(self, ident, key, title, factory):
        self.panels.append((ident, key, title))

    def remove_extension_panels(self, ident):
        self.panels = [entry for entry in self.panels if entry[0] != ident]

    def show_extension_panel(self, ident, key):
        self.shown.append((ident, key))

    def import_paths(self, paths):
        return []

    def run_command(self, ident, command_id, args):
        import command_layer
        return command_layer.run(self.editor, command_id, args, source_name=f"extension:{ident}")

    def start_background(self, work, done, failed, label):
        import threading
        self.jobs.append(label)
        try:
            result = work(threading.Event(), lambda *values: None)
        except Exception as error:  # noqa: BLE001 - reported through failed, as the app does
            failed(str(error))
            return
        done(result)

    def brand_kit_payload(self):
        return None

    def provider_consent(self, provider_id):
        return False

    def selected_clip_ids(self):
        return []

    def check_media(self, path):
        return {"status": "ok", "score": 0.0}

    def asset_library(self):
        import asset_library
        return asset_library.AssetLibrary(self.data_dir)

    def playhead_ms(self):
        return 0

    # -- v2.2 (docs/PUBLISHING.md section 1) -----------------------------------------------------------
    def export_project(self, settings, out_path, progress=None, cancel=None):
        from main_window import export_work
        from self_test import realize
        self.exports.append(dict(settings))
        work, _sound_only = export_work(realize(self.editor.project), Path(out_path), settings,
                                        overwrite=bool(settings.get("overwrite")), content_policy=self.content_policy)
        return work(cancel, progress)

    def markers(self):
        return extensions.project_markers(self.editor.project)

    def sequence_shape(self):
        return extensions.sequence_shape(self.editor.project)

    def transcript_text(self, max_chars=6000):
        return extensions.transcript_text(self.editor.project, max_chars)

    def caption_texts(self):
        return extensions.caption_texts(self.editor.project)

    def frame_at(self, at_ms, out_png, height=720):
        from media_engine import render_frame
        from self_test import realize
        project = realize(self.editor.project)
        return render_frame(project, min(at_ms, max(0, project.duration_ms - 1)), Path(out_png), height=height,
                            overwrite=True)

    def open_url(self, url):
        self.opened.append(url)


def package_copy(root: Path, *, version: str | None = None, **manifest_changes) -> Path:
    """A copy of the package with a changed version or manifest (the original is never touched)."""
    target = root / "pkg" / "publishing"
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(PACKAGE_DIR, target, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    manifest = json.loads((target / "extension.json").read_text(encoding="utf-8"))
    if version:
        manifest["version"] = version
        (target / "VERSION").write_text(version + "\n", encoding="utf-8")
    manifest.update(manifest_changes)
    (target / "extension.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return target


class ManifestTests(unittest.TestCase):
    def test_manifest_fields_follow_the_contract(self):
        self.assertEqual(MANIFEST["id"], "publishing")
        self.assertEqual(MANIFEST["name"], "Publish")
        self.assertEqual(MANIFEST["version"], VERSION)
        self.assertEqual(MANIFEST["api_version"], 2)
        self.assertEqual(MANIFEST["cutroom_versions"], ">=0.5.0,<1.0")
        self.assertEqual(MANIFEST["command_prefix"], "publish")
        self.assertEqual(MANIFEST["entry"], "main.py")
        self.assertTrue(MANIFEST["self_check"])
        self.assertEqual(MANIFEST["permissions"],
                         ["commands", "read_project", "panel", "background_jobs", "network", "render", "publishing",
                          "command_layer", "model_providers"])
        self.assertIn("private", MANIFEST["description"])
        for name in ("main.py", "publishing.py", "platforms.py", "checks.py", "panel.py", "VERSION", "README.md",
                     "CHANGELOG.md"):
            self.assertTrue((PACKAGE_DIR / name).is_file(), name)
        self.assertIn(f"## {VERSION}", (PACKAGE_DIR / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_every_declared_permission_exists_in_the_core_and_publishing_is_real(self):
        unknown = [name for name in MANIFEST["permissions"] if name not in extensions.PERMISSIONS]
        self.assertEqual(unknown, [])
        if not PUBLISHING_REAL:
            self.skipTest("waits for the core: the publishing permission is still marked reserved")
        self.assertIn("Upload", extensions.PERMISSIONS["publishing"])

    def test_manifest_validates_against_the_core_manifest(self):
        manifest = extensions.read_manifest(PACKAGE_DIR)
        self.assertIsInstance(manifest, extensions.Manifest)
        self.assertEqual(manifest.id, "publishing")
        self.assertEqual(manifest.permissions, tuple(MANIFEST["permissions"]))
        self.assertTrue(manifest.self_check)
        self.assertEqual(getattr(manifest, "command_prefix", "publish"), "publish")

    def test_the_built_zip_holds_the_package_without_tests(self):
        build = load_build()
        with tempfile.TemporaryDirectory(prefix="publishing-build-") as folder:
            archive = build.build_zip(Path(folder))
            self.assertEqual(archive.name, f"CutroomPublishing-{VERSION}.zip")
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
        for name in ("publishing/extension.json", "publishing/main.py", "publishing/publishing.py",
                     "publishing/platforms.py", "publishing/checks.py", "publishing/panel.py", "publishing/VERSION",
                     "publishing/README.md", "publishing/CHANGELOG.md"):
            self.assertIn(name, names)
        self.assertFalse(any("/tests/" in name or "__pycache__" in name or name.endswith(".pyc") for name in names),
                         names)
        self.assertTrue(callable(getattr(build, "run_tests", None)), "the build runs the tests first")
        self.assertIn("run_tests", inspect.getsource(build.main))
        self.assertIn("publishing.iss", inspect.getsource(build.make_installer))
        self.assertTrue((REPO_ROOT / "installer" / "publishing.iss").is_file())


@unittest.skipIf(MISSING_V22, SKIP_V22)
class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """Cutroom's export draws its text graphics with Qt: the app has a QApplication, so the test makes one."""
        from PySide6.QtWidgets import QApplication
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="publishing-install-")
        self.root = Path(self.temporary.name)
        self.host = Host(self.root / "appdata")
        self.manager = ExtensionManager(self.root / "appdata" / "extensions", self.host)

    def tearDown(self):
        if "publishing" in self.manager.records:
            self.manager.remove("publishing")
        self.temporary.cleanup()

    def data_dir(self) -> Path:
        return self.root / "appdata" / "extensions-data" / "publishing"

    def test_install_from_folder_activates_the_panel_and_the_menu_command(self):
        record = self.manager.install(PACKAGE_DIR)
        self.assertEqual(record.manifest.id, "publishing")
        self.assertEqual(record.manifest.version, VERSION)
        self.assertEqual(record.error, "", "activation must not fail")
        installed = self.root / "appdata" / "extensions" / "publishing"
        for name in ("extension.json", "main.py", "publishing.py", "platforms.py", "checks.py", "panel.py",
                     "VERSION", "README.md", "CHANGELOG.md"):
            self.assertTrue((installed / name).is_file(), name)
        self.assertEqual([title for title, _callback, _shortcut in record.commands], ["Publish..."])
        self.assertEqual(self.host.panels, [("publishing", "publish", "Publish")])
        _title, callback, _shortcut = record.commands[0]
        self.assertTrue(self.manager.run_command("publishing", callback))
        self.assertEqual(self.host.shown, [("publishing", "publish")])

    def test_the_four_commands_run_their_examples_on_the_registered_fixture(self):
        import command_fixtures
        import command_layer
        self.manager.install(PACKAGE_DIR)
        self.assertIn("publishing", command_fixtures.FIXTURES)
        for ident in COMMANDS:
            with self.subTest(command=ident):
                spec = command_layer.REGISTRY[ident]
                editor, args = command_fixtures.prepare(spec)
                before = editor.project.to_dict()
                value = getattr(editor, spec.method)(**args)
                self.assertEqual(editor.project.to_dict(), before, "expect same: the project does not change")
                self.assertIsNotNone(value)
                if ident == "publish.upload":
                    self.assertEqual(value["state"], "uploaded")
                    self.assertTrue(Path(value["folder"], "metadata.json").is_file())
        self.assertEqual(self.host.exports, [], "the fixture never exports the host's project")
        self.assertEqual(self.host.opened, [])
        self.manager.remove("publishing")
        for ident in COMMANDS:
            self.assertNotIn(ident, command_layer.REGISTRY, "removed with the extension")
        self.assertNotIn("publishing", command_fixtures.FIXTURES)

    def test_install_from_the_built_zip_without_tests(self):
        build = load_build()
        archive = build.build_zip(self.root / "dist")
        record = self.manager.install(archive)
        self.assertEqual(record.manifest.id, "publishing")
        self.assertEqual(record.error, "")
        self.assertFalse((self.root / "appdata" / "extensions" / "publishing" / "tests").exists())

    def test_update_to_a_higher_version_keeps_the_data_dir(self):
        self.manager.install(PACKAGE_DIR)
        data = self.data_dir()
        data.mkdir(parents=True, exist_ok=True)
        (data / "packages.json").write_text('{"format": "cutroom-publish-packages", "version": 1, "packages": []}',
                                            encoding="utf-8")
        newer = package_copy(self.root, version="0.1.1")
        record = self.manager.install(newer, replace=True)
        self.assertEqual(record.manifest.version, "0.1.1")
        self.assertEqual(record.error, "")
        self.assertTrue((data / "packages.json").is_file(), "an update keeps the queue")
        with self.assertRaises(ExtensionError):
            self.manager.install(newer)  # No silent replace.

    def test_uninstall_leaves_nothing_behind(self):
        self.manager.install(PACKAGE_DIR)
        data = self.data_dir()
        (data / "exports").mkdir(parents=True, exist_ok=True)
        (data / "exports" / "x.mp4").write_bytes(b"x")
        self.manager.remove("publishing")
        folder = self.root / "appdata" / "extensions"
        self.assertEqual([p.name for p in folder.iterdir()], ["extensions-state.json"])
        self.assertNotIn("publishing", self.manager.records)
        if KEEPS_DATA:
            self.assertFalse(data.exists(), "remove() without keep_data removes the extension's data too")
        self.assertTrue((PACKAGE_DIR / "main.py").is_file(), "the repository package is never touched")

    def test_cutroom_version_mismatch_is_refused_with_the_reason(self):
        too_new = package_copy(self.root, cutroom_versions=">=9.0,<10")
        with self.assertRaises(ExtensionError) as caught:
            self.manager.install(too_new)
        self.assertIn("9.0", str(caught.exception))

    def test_run_self_check_passes_without_network_or_sign_in(self):
        self.manager.install(PACKAGE_DIR)
        report = self.manager.run_self_check("publishing")
        self.assertTrue(report.get("ok"), report)
        detail = report.get("detail", "")
        for words in ("chapters Intro, Part two, Part three", "with api.export", "LUFS", "removed"):
            self.assertIn(words, detail)
        self.assertEqual(self.host.exports[0]["width"], 320, "the check's export is small")
        self.assertEqual(self.host.opened, [], "no sign-in page was opened")


if __name__ == "__main__":
    unittest.main()
