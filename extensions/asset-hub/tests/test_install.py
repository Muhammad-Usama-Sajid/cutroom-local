"""Install, update and uninstall of the packaged extension through ``extensions.ExtensionManager`` (the test host
pattern of tests/test_extensions.py and extensions/template-studio/tests/test_install.py), the manifest against
``extensions.Manifest`` and ``extensions.PERMISSIONS``, the built zip, and the install check the Self-Test runs.

The manifest declares the two permissions of Extension API v2.1 (``command_layer`` and ``asset_library``). Until
the core adds them to ``extensions.PERMISSIONS`` the manager refuses the manifest, so the tests that install the
package skip with a message naming them; the rest (the manifest's fields, the zip, the samples) runs now.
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
NEW_PERMISSIONS = ("command_layer", "asset_library")
MISSING_PERMISSIONS = [name for name in NEW_PERMISSIONS if name not in extensions.PERMISSIONS]
V2 = getattr(extensions, "API_VERSION", 1) >= 2
HAS_SELF_CHECK = hasattr(ExtensionManager, "run_self_check")
V21_NAMES = ("register_command", "register_fixture", "check_media", "playhead_ms")
HAS_V21 = (all(hasattr(extensions.ExtensionAPI, name) for name in V21_NAMES)
           and hasattr(extensions, "_AssetLibrary") and hasattr(extensions, "_Secrets"))
KEEPS_DATA = "keep_data" in inspect.signature(ExtensionManager.remove).parameters
SKIP_MISSING = (f"waits for the core: {', '.join(MISSING_PERMISSIONS)} not in extensions.PERMISSIONS yet"
                if MISSING_PERMISSIONS else "")


def load_build():
    spec = importlib.util.spec_from_file_location("build_asset_hub", REPO_ROOT / "build_asset_hub.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AutoEdit:
    def __init__(self, data_dir: Path):
        from ai_providers import AISettings
        self.settings = AISettings(data_dir)


class Host:
    """The window as the manager sees it (v1 calls plus the v2 services; the v2.1 ones when the core has them)."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.messages: list[str] = []
        self.panels: list[tuple[str, str, str]] = []
        self.shown: list[tuple[str, str]] = []
        self.jobs: list[str] = []
        self.auto_edit = AutoEdit(self.data_dir)
        from project import Editor
        self.editor = Editor()
        import template_format
        self.template_store = template_format.TemplateStore(self.data_dir / "templates")

    def project_copy(self):
        return deepcopy(self.editor.project)

    def apply_edit(self, operation):
        return True

    def show_status(self, text):
        self.messages.append(text)

    def add_extension_panel(self, ident, key, title, factory):
        self.panels.append((ident, key, title))

    def show_extension_panel(self, ident, key):
        self.shown.append((ident, key))

    def import_paths(self, paths):
        return []

    def run_command(self, ident, command_id, args):
        import command_layer
        return command_layer.run(self.editor, command_id, args, source_name=f"extension:{ident}")

    def start_background(self, work, done, failed, label):
        self.jobs.append(label)

        class Cancel:
            def is_set(self):
                return False
        try:
            result = work(Cancel(), lambda text: None)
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

    # -- v2.1 services (the contract's section 1); the content check is a stand-in: every file is fine -------
    def check_media(self, path):
        return {"status": "ok", "score": 0.0}

    def asset_library(self):
        import asset_library
        return asset_library.AssetLibrary(self.data_dir)

    def playhead_ms(self):
        return 0


def package_copy(root: Path, *, version: str | None = None, **manifest_changes) -> Path:
    """A copy of the package with a changed version or manifest (the original is never touched)."""
    target = root / "pkg" / "asset-hub"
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
        self.assertEqual(MANIFEST["id"], "asset-hub")
        self.assertEqual(MANIFEST["name"], "Asset Hub")
        self.assertEqual(MANIFEST["version"], VERSION)
        self.assertEqual(MANIFEST["api_version"], 2)
        self.assertEqual(MANIFEST["cutroom_versions"], ">=0.5.0,<1.0")
        self.assertEqual(MANIFEST["command_prefix"], "asset")
        self.assertEqual(MANIFEST["entry"], "main.py")
        self.assertTrue(MANIFEST["self_check"])
        self.assertEqual(MANIFEST["permissions"],
                         ["commands", "read_project", "edit_project", "panel", "background_jobs", "network",
                          "media_import", "templates", "model_providers", "render", "command_layer", "asset_library"])
        self.assertIn("licence", MANIFEST["description"].lower())
        for name in ("main.py", "hub.py", "sources.py", "panel.py", "VERSION", "README.md", "CHANGELOG.md",
                     "templates/pop-in.json", "templates/ken-burns.json", "templates/icon-spin.json",
                     "samples/sample-icon.svg", "samples/sample-photo.png", "samples/LICENCE.txt"):
            self.assertTrue((PACKAGE_DIR / name).is_file(), name)
        self.assertEqual((PACKAGE_DIR / "VERSION").read_text(encoding="utf-8").strip(), VERSION)
        self.assertIn(f"## {VERSION}", (PACKAGE_DIR / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_every_declared_permission_exists_in_the_core(self):
        unknown = [name for name in MANIFEST["permissions"] if name not in extensions.PERMISSIONS]
        if unknown and set(unknown) <= set(NEW_PERMISSIONS):
            self.skipTest(f"waits for the core: {', '.join(unknown)} not in extensions.PERMISSIONS yet")
        self.assertEqual(unknown, [])

    @unittest.skipIf(MISSING_PERMISSIONS, SKIP_MISSING)
    def test_manifest_validates_against_the_core_manifest(self):
        manifest = extensions.read_manifest(PACKAGE_DIR)
        self.assertIsInstance(manifest, extensions.Manifest)
        self.assertEqual(manifest.id, "asset-hub")
        self.assertEqual(manifest.permissions, tuple(MANIFEST["permissions"]))
        self.assertTrue(manifest.self_check)
        self.assertEqual(getattr(manifest, "command_prefix", "asset"), "asset")

    def test_the_built_zip_holds_the_package_without_tests(self):
        build = load_build()
        with tempfile.TemporaryDirectory(prefix="asset-hub-build-") as folder:
            archive = build.build_zip(Path(folder))
            self.assertEqual(archive.name, f"CutroomAssetHub-{VERSION}.zip")
            with zipfile.ZipFile(archive) as bundle:
                names = bundle.namelist()
        for name in ("asset-hub/extension.json", "asset-hub/main.py", "asset-hub/hub.py", "asset-hub/sources.py",
                     "asset-hub/panel.py", "asset-hub/templates/pop-in.json", "asset-hub/samples/sample-icon.svg",
                     "asset-hub/samples/sample-photo.png"):
            self.assertIn(name, names)
        self.assertFalse(any("/tests/" in name or "__pycache__" in name or name.endswith(".pyc") for name in names),
                         names)
        self.assertTrue(callable(getattr(build, "run_tests", None)), "the build runs the tests first")
        self.assertIn("run_tests", inspect.getsource(build.main))


@unittest.skipUnless(V2, "waits for Extension API v2 in extensions.py")
@unittest.skipIf(MISSING_PERMISSIONS, SKIP_MISSING)
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="asset-hub-install-")
        self.root = Path(self.temporary.name)
        self.host = Host(self.root / "appdata")
        self.manager = ExtensionManager(self.root / "appdata" / "extensions", self.host)

    def tearDown(self):
        self.temporary.cleanup()

    def data_dir(self) -> Path:
        return self.root / "appdata" / "extensions-data" / "asset-hub"

    def test_install_from_folder_activates_the_panel_and_the_menu_commands(self):
        record = self.manager.install(PACKAGE_DIR)
        self.assertEqual(record.manifest.id, "asset-hub")
        self.assertEqual(record.manifest.version, VERSION)
        self.assertEqual(record.error, "", "activation must not fail")
        installed = self.root / "appdata" / "extensions" / "asset-hub"
        for name in ("extension.json", "main.py", "hub.py", "sources.py", "panel.py", "VERSION", "README.md",
                     "CHANGELOG.md", "templates/pop-in.json", "samples/sample-icon.svg"):
            self.assertTrue((installed / name).is_file(), name)
        self.assertEqual([title for title, _callback, _shortcut in record.commands],
                         ["Asset Hub...", "Import From Browser Download..."])
        self.assertEqual(self.host.panels, [("asset-hub", "hub", "Asset Hub")])
        title, callback, _shortcut = record.commands[0]
        self.assertTrue(self.manager.run_command("asset-hub", callback))
        self.assertEqual(self.host.shown, [("asset-hub", "hub")])
        names = {item["name"] for item in self.host.template_store.list()}
        self.assertTrue({"Asset Hub: Pop-in", "Asset Hub: Ken Burns", "Asset Hub: Icon spin"} <= names,
                        "activation saves the three finishing templates into the core library")

    @unittest.skipUnless(HAS_V21, "waits for the v2.1 api additions (register_command and the rest)")
    def test_install_registers_the_five_commands_and_the_fixture(self):
        import command_fixtures
        import command_layer
        self.manager.install(PACKAGE_DIR)
        for ident in ("asset.search", "asset.fetch", "asset.generate", "asset.finish", "asset.credits"):
            self.assertIn(ident, command_layer.REGISTRY)
        self.assertIn("asset-hub", command_fixtures.FIXTURES)
        self.manager.remove("asset-hub")
        for ident in ("asset.search", "asset.fetch", "asset.generate", "asset.finish", "asset.credits"):
            self.assertNotIn(ident, command_layer.REGISTRY, "removed with the extension")
        self.assertNotIn("asset-hub", command_fixtures.FIXTURES)

    def test_install_from_the_built_zip_without_tests(self):
        build = load_build()
        archive = build.build_zip(self.root / "dist")
        record = self.manager.install(archive)
        self.assertEqual(record.manifest.id, "asset-hub")
        self.assertEqual(record.error, "")
        self.assertFalse((self.root / "appdata" / "extensions" / "asset-hub" / "tests").exists())

    def test_update_to_a_higher_version_keeps_the_data_dir(self):
        self.manager.install(PACKAGE_DIR)
        data = self.data_dir()
        data.mkdir(parents=True, exist_ok=True)
        (data / "settings.json").write_text('{"free_tier_notice_shown": true}', encoding="utf-8")
        newer = package_copy(self.root, version="0.1.1")
        record = self.manager.install(newer, replace=True)
        self.assertEqual(record.manifest.version, "0.1.1")
        self.assertEqual(record.error, "")
        self.assertTrue((data / "settings.json").is_file(), "an update keeps the extension's data")
        with self.assertRaises(ExtensionError):
            self.manager.install(newer)  # No silent replace.

    def test_uninstall_leaves_nothing_behind(self):
        self.manager.install(PACKAGE_DIR)
        data = self.data_dir()
        data.mkdir(parents=True, exist_ok=True)
        (data / "downloads").mkdir()
        (data / "downloads" / "x.png").write_bytes(b"x")
        self.manager.remove("asset-hub")
        folder = self.root / "appdata" / "extensions"
        self.assertEqual([p.name for p in folder.iterdir()], ["extensions-state.json"])
        self.assertNotIn("asset-hub", self.manager.records)
        if KEEPS_DATA:
            self.assertFalse(data.exists(), "remove() without keep_data removes the extension's data too")
        self.assertTrue((PACKAGE_DIR / "main.py").is_file(), "the repository package is never touched")

    def test_cutroom_version_mismatch_is_refused_with_the_reason(self):
        too_new = package_copy(self.root, cutroom_versions=">=9.0,<10")
        with self.assertRaises(ExtensionError) as caught:
            self.manager.install(too_new)
        self.assertIn("9.0", str(caught.exception))

    @unittest.skipUnless(HAS_SELF_CHECK, "waits for ExtensionManager.run_self_check")
    @unittest.skipUnless(HAS_V21, "waits for the v2.1 api additions (asset_library, check_media)")
    def test_run_self_check_passes_without_network_or_key(self):
        self.manager.install(PACKAGE_DIR)
        report = self.manager.run_self_check("asset-hub")
        self.assertTrue(report.get("ok"), report)
        self.assertIn("placeholder card", report.get("detail", ""))
        self.assertIn("removed", report.get("detail", ""))


if __name__ == "__main__":
    unittest.main()
