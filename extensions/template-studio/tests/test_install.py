"""Install, update and uninstall of the packaged extension through ``extensions.ExtensionManager`` (the test host
pattern of tests/test_extensions.py), and the install check the Self-Test runs.

The host here is a stand-in with the v2 services the manager asks for (docs/EXTENSION_API_V2.md section 3):
``editor``, ``data_dir``, ``auto_edit.settings`` (the real offline AISettings in a temporary folder),
``add_extension_panel`` / ``show_extension_panel``, ``start_background`` (runs the work at once),
``brand_kit_payload``, ``provider_consent`` (always no: nothing leaves the PC in a test) and ``template_store``
(the core's TemplateStore in a temporary folder, when template_format.py exists). Tests that need a part of the
core that has not landed yet skip with the reason.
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
V2 = getattr(extensions, "API_VERSION", 1) >= 2
HAS_SELF_CHECK = hasattr(ExtensionManager, "run_self_check")
KEEPS_DATA = "keep_data" in inspect.signature(ExtensionManager.remove).parameters
try:
    import template_format  # noqa: F401
    HAS_FORMAT = True
except ImportError:
    HAS_FORMAT = False


def load_build():
    spec = importlib.util.spec_from_file_location("build_template_studio", REPO_ROOT / "build_template_studio.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class AutoEdit:
    def __init__(self, data_dir: Path):
        from ai_providers import AISettings
        self.settings = AISettings(data_dir)


class Host:
    """The window as the manager sees it (v1 calls plus the v2 services)."""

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
        self.template_store = None
        if HAS_FORMAT:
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

    def start_background(self, work, done, failed, label):
        self.jobs.append(label)

        class Cancel:
            def is_set(self):
                return False
        try:
            result = work(Cancel(), lambda text: None)
        except Exception as error:
            failed(str(error))
            return
        done(result)

    def brand_kit_payload(self):
        return None

    def provider_consent(self, provider_id):
        return False


def package_copy(root: Path, *, version: str | None = None, **manifest_changes) -> Path:
    """A copy of the package with a changed version or manifest (the original is never touched)."""
    target = root / "pkg" / "template-studio"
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


@unittest.skipUnless(V2, "waits for Extension API v2 in extensions.py")
class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="template-studio-install-")
        self.root = Path(self.temporary.name)
        self.host = Host(self.root / "appdata")
        self.manager = ExtensionManager(self.root / "appdata" / "extensions", self.host)

    def tearDown(self):
        self.temporary.cleanup()

    def data_dir(self) -> Path:
        return self.root / "appdata" / "extensions-data" / "template-studio"

    def test_install_from_folder_activates_the_panel_and_the_commands(self):
        record = self.manager.install(PACKAGE_DIR)
        self.assertEqual(record.manifest.id, "template-studio")
        self.assertEqual(record.manifest.version, VERSION)
        self.assertEqual(record.error, "", "activation must not fail")
        installed = self.root / "appdata" / "extensions" / "template-studio"
        for name in ("extension.json", "main.py", "studio.py", "panel.py", "VERSION", "README.md", "CHANGELOG.md"):
            self.assertTrue((installed / name).is_file(), name)
        self.assertEqual([title for title, _callback, _shortcut in record.commands],
                         ["Open Template Studio", "Save Selection as Template..."])
        self.assertEqual(self.host.panels, [("template-studio", "studio", "Template Studio")])
        title, callback, _shortcut = record.commands[0]
        self.assertTrue(self.manager.run_command("template-studio", callback))
        self.assertEqual(self.host.shown, [("template-studio", "studio")])

    def test_install_from_the_built_zip_without_tests(self):
        build = load_build()
        archive = build.build_zip(self.root / "dist")
        self.assertEqual(archive.name, f"CutroomTemplateStudio-{VERSION}.zip")
        with zipfile.ZipFile(archive) as bundle:
            names = bundle.namelist()
        self.assertIn("template-studio/extension.json", names)
        self.assertIn("template-studio/main.py", names)
        self.assertFalse(any("/tests/" in name or "__pycache__" in name or name.endswith(".pyc") for name in names),
                         names)
        record = self.manager.install(archive)
        self.assertEqual(record.manifest.id, "template-studio")
        self.assertEqual(record.error, "")
        self.assertFalse((self.root / "appdata" / "extensions" / "template-studio" / "tests").exists())

    def test_update_to_a_higher_version_keeps_the_data_dir(self):
        self.manager.install(PACKAGE_DIR)
        data = self.data_dir()
        data.mkdir(parents=True, exist_ok=True)
        (data / "settings.json").write_text('{"self_check_uses_model": false}', encoding="utf-8")
        newer = package_copy(self.root, version="0.1.1")
        record = self.manager.install(newer, replace=True)
        self.assertEqual(record.manifest.version, "0.1.1")
        self.assertEqual(record.error, "")
        self.assertEqual((self.root / "appdata" / "extensions" / "template-studio" / "VERSION").read_text().strip(),
                         "0.1.1")
        self.assertTrue((data / "settings.json").is_file(), "an update keeps the extension's data")
        with self.assertRaises(ExtensionError):
            self.manager.install(newer)  # No silent replace.

    def test_uninstall_leaves_nothing_behind(self):
        self.manager.install(PACKAGE_DIR)
        data = self.data_dir()
        data.mkdir(parents=True, exist_ok=True)
        (data / "previews").mkdir()
        (data / "previews" / "p.png").write_bytes(b"x")
        self.manager.remove("template-studio")
        folder = self.root / "appdata" / "extensions"
        self.assertEqual([p.name for p in folder.iterdir()], ["extensions-state.json"])
        self.assertNotIn("template-studio", self.manager.records)
        if KEEPS_DATA:
            self.assertFalse(data.exists(), "remove() without keep_data removes the extension's data too")
        self.assertTrue((PACKAGE_DIR / "main.py").is_file(), "the repository package is never touched")

    def test_cutroom_version_mismatch_is_refused_with_the_reason(self):
        too_new = package_copy(self.root, cutroom_versions=">=9.0,<10")
        with self.assertRaises(ExtensionError) as caught:
            self.manager.install(too_new)
        self.assertIn("9.0", str(caught.exception))

    @unittest.skipUnless(HAS_SELF_CHECK, "waits for ExtensionManager.run_self_check")
    @unittest.skipUnless(HAS_FORMAT, "waits for template_format.py (the core template format)")
    def test_run_self_check_passes_with_the_built_in_example_when_no_model_is_configured(self):
        self.manager.install(PACKAGE_DIR)
        report = self.manager.run_self_check("template-studio")
        self.assertTrue(report.get("ok"), report)
        self.assertIn("built-in example", report.get("detail", ""))
        self.assertIn("deleted", report.get("detail", ""))
        self.assertEqual(self.host.template_store.list(), [], "the check leaves no template in the library")
        self.assertFalse((self.data_dir() / "self-check-preview.png").exists())

    @unittest.skipUnless(HAS_FORMAT, "waits for template_format.py (the core template format)")
    def test_selection_template_passes_the_core_validator_and_the_core_examples_pass_the_data_gate(self):
        from effects import Graphic
        from project import Clip, Project, Source
        spec = importlib.util.spec_from_file_location("cutroom_extension_template_studio.studio",
                                                      PACKAGE_DIR / "studio.py")
        studio = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(studio)
        project = Project.new("Seq")
        project.sources.append(Source("g1", "", "Title", "Graphic", 3000, True, False, 1920, 1080, 30.0,
                                      graphic=Graphic(kind="text", text="Hello")))
        project.sources.append(Source("g2", "", "Box", "Graphic", 3000, True, False, 1920, 1080, 30.0,
                                      graphic=Graphic(kind="rectangle", text="", color="#2358a8")))
        project.clips.append(Clip("c1", "g1", "v2", 1000, 0, 3000))
        project.clips.append(Clip("c2", "g2", "v1", 1000, 0, 3000))
        project.validate()
        template, assets = studio.selection_template(deepcopy(project), ["c1", "c2"], name="Real card")
        self.assertEqual(template_format.problems(template), [])
        self.assertEqual([p["key"] for p in template["parameters"]],
                         ["box_color", "title_text", "title_color", "title_font", "length"])
        self.assertEqual(assets, {})
        for example in template_format.EXAMPLES:
            self.assertEqual(studio.own_problems(example), [], example.get("name"))
            self.assertEqual(template_format.problems(example), [], example.get("name"))
        store = template_format.TemplateStore(self.root / "library")
        ident = store.save(template)
        self.assertEqual([item["name"] for item in store.list()], ["Real card"])
        instance = template_format.instantiate(store.get(ident), studio.defaults_of(template), "16:9")
        self.assertTrue(instance.get("clips"))


if __name__ == "__main__":
    unittest.main()
