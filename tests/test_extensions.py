"""Installable extensions: validation, safe install, isolation, one-undo edits; API v2 (step 11), v2.1 (step 12:
the extension's own command-layer commands and fixtures, check_media, the asset library, secrets, the playhead) and
v2.2 (step 13: the publishing permission, export through Export Media's work, loudness, markers, the sequence's
shape, the transcript, caption texts, spelling flags, a frame of the open project, open_url)."""

import base64
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

import command_layer
from extensions import PERMISSIONS, ExtensionError, ExtensionManager, permission_lines, read_manifest

EXAMPLE = Path(__file__).resolve().parents[1] / "extensions_examples" / "marker-tools"


def write_extension(folder, body, **manifest):
    folder.mkdir(parents=True, exist_ok=True)
    data = {"id": folder.name, "name": "Test", "version": "1", "api_version": 1, "entry": "main.py",
            "permissions": ["commands", "read_project", "edit_project"]} | manifest
    (folder / "extension.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / "main.py").write_text(body, encoding="utf-8")
    return folder


class Host:
    def __init__(self):
        self.messages = []

    def project_copy(self):
        return None

    def apply_edit(self, operation):
        return True

    def show_status(self, text):
        self.messages.append(text)


class ExtensionManagerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext-")
        self.root = Path(self.temporary.name)
        self.manager = ExtensionManager(self.root / "installed", Host())

    def tearDown(self):
        self.temporary.cleanup()

    def test_manifest_validation(self):
        good = write_extension(self.root / "pkg" / "ok-ext", "def activate(api): pass\n")
        self.assertEqual(read_manifest(good).id, "ok-ext")
        for bad in ({"id": "Bad ID"}, {"api_version": 2}, {"entry": "../x.py"}, {"permissions": ["network"]},
                    {"name": ""}):
            folder = write_extension(self.root / "bad" / "bad-ext", "def activate(api): pass\n", **bad)
            with self.assertRaises(ExtensionError, msg=str(bad)):
                read_manifest(folder)
            shutil.rmtree(folder)

    def test_install_enable_disable_persist_and_remove(self):
        package = write_extension(self.root / "pkg" / "hello", "def activate(api):\n    api.add_command('Hi', lambda: api.show_status('hi'))\n")
        record = self.manager.install(package)
        self.assertTrue(record.enabled)
        self.assertEqual([c[0] for c in record.commands], ["Hi"])
        self.manager.set_enabled("hello", False)
        reloaded = ExtensionManager(self.root / "installed", Host())
        self.assertFalse(reloaded.records["hello"].enabled)
        with self.assertRaises(ExtensionError):
            self.manager.install(package)  # Already installed, no silent replace.
        self.manager.remove("hello")
        self.assertFalse((self.root / "installed" / "hello").exists())
        self.assertTrue(package.exists(), "The original package is never touched")

    def test_zip_install_and_unsafe_zip_rejected(self):
        package = write_extension(self.root / "pkg" / "zipped", "def activate(api): pass\n")
        good = self.root / "good.zip"
        with zipfile.ZipFile(good, "w") as archive:
            for path in package.iterdir():
                archive.write(path, f"zipped/{path.name}")
        self.assertEqual(self.manager.install(good).manifest.id, "zipped")
        evil = self.root / "evil.zip"
        with zipfile.ZipFile(evil, "w") as archive:
            archive.writestr("extension.json", (package / "extension.json").read_text())
            archive.writestr("../outside.py", "print('x')")
        with self.assertRaises(ExtensionError):
            self.manager.install(evil)
        self.assertFalse((self.root / "outside.py").exists())

    def test_failures_are_isolated_and_permissions_enforced(self):
        broken = write_extension(self.root / "pkg" / "broken", "def activate(api):\n    raise RuntimeError('boom')\n")
        record = self.manager.install(broken)
        self.assertIn("boom", record.error)
        no_edit = write_extension(self.root / "pkg" / "readonly",
                                  "def activate(api):\n    api.add_command('Try', lambda: api.edit(lambda e: None))\n",
                                  permissions=["commands"])
        record = self.manager.install(no_edit)
        title, callback, _ = record.commands[0]
        self.assertFalse(self.manager.run_command("readonly", callback))
        self.assertIn("edit_project", record.error)
        self.assertEqual(record.commands, [], "A failing command disables the extension for the session")


PANEL_DEMO = Path(__file__).resolve().parents[1] / "extensions_examples" / "panel-demo"
V2_PERMISSIONS = ["commands", "read_project", "edit_project", "templates", "model_providers", "render", "panel",
                  "media_import", "background_jobs", "network", "command_layer", "asset_library"]


class _ScriptedScore:
    """A content classifier that answers the host's current score (no explicit material, no model)."""

    def __init__(self, host):
        self.host = host

    def score(self, _picture) -> float:
        return self.host.score


def write_v2(folder, body, **manifest):
    data = {"api_version": 2, "cutroom_versions": ">=0.1,<99", "permissions": V2_PERMISSIONS, "self_check": False}
    data.update(manifest)
    return write_extension(folder, body, **data)


class HostV2(Host):
    """The window's v2 services, scripted: a real Editor and real model settings, panels and jobs recorded."""

    def __init__(self, data_dir):
        super().__init__()
        import command_catalog
        from ai_providers import AISettings
        from project import Editor
        command_catalog.install_commands()
        self.data_dir = Path(data_dir)
        self.editor = Editor()
        self.auto_edit = type("AutoEdit", (), {})()
        self.auto_edit.settings = AISettings(self.data_dir)
        self.consent_answer = True
        self.consent_asked = 0
        self.panels = []
        self.jobs = []
        self.imported = []
        self.kit = {"id": "kit", "name": "Test kit"}
        self.selection = ["c1", "c2"]
        self.playhead = 2500
        self.score = 0.05  # What the scripted content classifier answers (v2.1 check_media).
        from content_policy import ContentPolicy
        self.content_policy = ContentPolicy(self.data_dir / "policy", classifier=_ScriptedScore(self))
        from vidu_memory import MemoryStore
        self.memory = MemoryStore(self.data_dir / "vidu")  # v2.2 spelling_flags: this host's own Vidu memory.
        self.exports = []  # v2.2: the Export Media values each api.export reached the host with.
        self.opened = []   # v2.2: the pages api.open_url asked for (never opened).

    def run_command(self, ident, command_id, args):
        return command_layer.run(self.editor, command_id, args, source_name=f"extension:{ident}")

    def provider_consent(self, provider_id, what="text"):
        settings = self.auto_edit.settings
        if settings.consented(provider_id, what):
            return True
        self.consent_asked += 1
        self.consent_kinds = getattr(self, "consent_kinds", []) + [what]
        if self.consent_answer:
            settings.record_consent(provider_id, True, what)
        return self.consent_answer

    def budget_guard(self, provider, provider_id, model, task):
        """As the window's: the open video's budget (a real ledger in this host's folder; nobody to ask)."""
        from ai_budget import Guard, GuardedProvider, VideoLedger
        ledger = VideoLedger(self.data_dir)
        self.guarded = getattr(self, "guarded", []) + [(provider_id, task)]
        return GuardedProvider(provider, Guard(ledger, self.editor.project.id), provider_id, model, task)

    def add_extension_panel(self, ident, key, title, factory):
        self.panels.append((ident, key, title, factory))

    def remove_extension_panels(self, ident):
        self.panels = [entry for entry in self.panels if entry[0] != ident]

    def show_extension_panel(self, ident, key):
        self.messages.append(f"show {ident}:{key}")

    def import_paths(self, paths):
        self.imported.extend(paths)
        return [f"source-{index}" for index, _path in enumerate(paths)]

    def start_background(self, work, done, failed, label):
        import threading
        self.jobs.append(label)
        try:
            done(work(threading.Event(), lambda value: None))
        except Exception as error:  # noqa: BLE001 - the fake host reports like Job does
            failed(str(error))

    def brand_kit_payload(self):
        return self.kit

    def selected_clip_ids(self):
        return list(self.selection)

    # v2.1 (step 12)
    def check_media(self, path):
        return self.content_policy.check_file(path)

    def asset_library(self):
        from asset_library import AssetLibrary
        return AssetLibrary(self.data_dir)

    def playhead_ms(self):
        return self.playhead

    # v2.2 (step 13): the window's services on this host's editor, Export Media's own export work included.
    def export_project(self, settings, out_path, progress=None, cancel=None):
        from main_window import export_work
        from project import Project
        self.exports.append(dict(settings))
        work, _sound_only = export_work(Project.from_dict(self.editor.project.to_dict()), Path(out_path), settings,
                                        overwrite=bool(settings.get("overwrite")), content_policy=self.content_policy)
        return work(cancel, progress)

    def markers(self):
        from extensions import project_markers
        return project_markers(self.editor.project)

    def sequence_shape(self):
        from extensions import sequence_shape
        return sequence_shape(self.editor.project)

    def transcript_text(self, max_chars=6000):
        from extensions import transcript_text
        return transcript_text(self.editor.project, max_chars)

    def caption_texts(self):
        from extensions import caption_texts
        return caption_texts(self.editor.project)

    def spelling_flags(self, texts):
        from extensions import spelling_flags
        return spelling_flags(texts, self.memory.spellings(self.editor.project.id))

    def frame_at(self, at_ms, out_png, height=720):
        from media_engine import render_frame
        from project import Project
        project = Project.from_dict(self.editor.project.to_dict())
        return render_frame(project, min(at_ms, max(0, project.duration_ms - 1)), Path(out_png), height=height,
                            overwrite=True)

    def open_url(self, url):
        self.opened.append(url)

    # v2.3 (step 14): vision, with this host's own caches in its data folder.
    def thumbnail_scores(self, count=6):
        from extensions import thumbnail_scores
        from project import Project
        return thumbnail_scores(Project.from_dict(self.editor.project.to_dict()), self.data_dir, count)

    # v2.4 (step 15): this host's own skill library in its data folder; each change the library shows is counted.
    def skill_store(self):
        if getattr(self, "_skills", None) is None:
            import skills
            self._skills = skills.SkillStore(self.data_dir)
        return self._skills

    def skills_changed(self):
        self.skill_changes = getattr(self, "skill_changes", 0) + 1


class ExtensionApiV2Tests(unittest.TestCase):
    """API version 2: the manifest's version range, each call's permission, the calls themselves."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext2-")
        self.root = Path(self.temporary.name)
        self.host = HostV2(self.root / "data")
        self.manager = ExtensionManager(self.root / "data" / "extensions", self.host)

    def tearDown(self):
        self.temporary.cleanup()

    def api_for(self, ident="probe", permissions=None, body="def activate(api):\n    api.keep = api\n"):
        """Install a v2 extension whose activate keeps its api object on the module, and return that api."""
        folder = write_v2(self.root / "pkg" / ident, "API = None\n\ndef activate(api):\n    global API\n    API = api\n",
                          **({"permissions": permissions} if permissions is not None else {}))
        record = self.manager.install(folder)
        self.assertEqual(record.error, "", record.error)
        return record.module.API

    def test_v2_manifest_rules(self):
        good = write_v2(self.root / "pkg" / "good-ext", "def activate(api): pass\n", self_check=True)
        manifest = read_manifest(good)
        self.assertEqual((manifest.api_version, manifest.cutroom_versions, manifest.self_check), (2, ">=0.1,<99", True))
        for bad, why in (({"cutroom_versions": ""}, "a v2 manifest must declare its versions"),
                         ({"cutroom_versions": "0.5"}, "a bare version is not a comparison"),
                         ({"cutroom_versions": ">=0.5.0,~1"}, "unknown operator"),
                         ({"permissions": ["fly"]}, "unknown permission"),
                         ({"self_check": "yes"}, "self_check is a bool"),
                         ({"api_version": 3}, "unsupported API version")):
            folder = write_v2(self.root / "bad" / "bad-ext", "def activate(api): pass\n", **bad)
            with self.assertRaises(ExtensionError, msg=why):
                read_manifest(folder)
            shutil.rmtree(folder)
        v1_with_v2 = write_extension(self.root / "bad" / "old-ext", "def activate(api): pass\n", permissions=["panel"])
        with self.assertRaises(ExtensionError, msg="v2 permissions need api_version 2"):
            read_manifest(v1_with_v2)
        # v2.1: the optional command prefix of the extension's command-layer commands.
        from extensions import command_method, command_prefix_for
        prefixed = read_manifest(write_v2(self.root / "pkg" / "asset-hub", "def activate(api): pass\n",
                                          command_prefix="asset"))
        self.assertEqual((prefixed.command_prefix, command_prefix_for(prefixed)), ("asset", "asset"))
        self.assertEqual(command_prefix_for(manifest), "good_ext", "Without one: the id with non-letters as '_'")
        self.assertEqual(command_method("asset-hub", "asset.search"), "ext_asset_hub_search")
        for bad in ({"command_prefix": "Asset"}, {"command_prefix": "a.b"}, {"command_prefix": 3}):
            folder = write_v2(self.root / "bad" / "bad-prefix", "def activate(api): pass\n", **bad)
            with self.assertRaisesRegex(ExtensionError, "command_prefix", msg=str(bad)):
                read_manifest(folder)
            shutil.rmtree(folder)
        with self.assertRaisesRegex(ExtensionError, "api_version 2"):
            read_manifest(write_extension(self.root / "bad" / "old-prefix", "def activate(api): pass\n",
                                          command_prefix="x"))
        for permission, words in (("command_layer", "Auto Edit can plan with them"), ("asset_library", "licences")):
            self.assertIn(words, PERMISSIONS[permission])
            self.assertEqual(permission_lines([permission]), [f"{permission}: {PERMISSIONS[permission]}"])

    def test_version_comparisons_and_words(self):
        from extensions import version_allowed, version_words
        self.assertTrue(version_allowed(">=0.5.0,<0.7", "0.6.9"))
        self.assertTrue(version_allowed(">=0.5.0,<0.7", "0.5.0"))
        self.assertFalse(version_allowed(">=0.5.0,<0.7", "0.7.0"))
        self.assertFalse(version_allowed(">=0.5.0,<0.7", "0.4.9"))
        self.assertTrue(version_allowed("==0.5.0", "0.5.0-beta"))
        self.assertTrue(version_allowed("", "0.5.0"))
        self.assertEqual(version_words(">=0.5.0,<0.7"), "0.5.0 to 0.6.x")
        self.assertEqual(version_words(">=0.5.0"), "0.5.0 or newer")
        self.assertEqual(version_words("<1.0"), "up to 0.x")
        self.assertEqual(version_words("==0.5.0"), "0.5.0 exactly")
        self.assertEqual(version_words(">0.5,<=0.9"), "after 0.5 to 0.9")

    def test_incompatible_version_refused_at_install_and_not_activated_at_startup(self):
        from version import APP_VERSION
        folder = write_v2(self.root / "pkg" / "future", "def activate(api):\n    api.add_command('X', lambda: None)\n",
                          cutroom_versions=">=99.0", name="Future")
        with self.assertRaises(ExtensionError) as refused:
            self.manager.install(folder)
        self.assertEqual(str(refused.exception), f"Future 1 needs Cutroom 99.0 or newer, this is {APP_VERSION}.")
        self.assertFalse((self.root / "data" / "extensions" / "future").exists())
        # Installed by an older Cutroom (or by hand), then this version starts: not activated, the reason kept.
        shutil.copytree(folder, self.root / "data" / "extensions" / "future")
        (self.root / "data" / "extensions" / "extensions-state.json").write_text(
            json.dumps({"format": "cutroom-local-extensions", "version": 1, "extensions": {"future": {"enabled": True}}}))
        started = ExtensionManager(self.root / "data" / "extensions", self.host)
        started.activate_enabled()
        record = started.records["future"]
        self.assertEqual(record.commands, [])
        self.assertIn("needs Cutroom 99.0 or newer", record.error)
        self.assertIn(APP_VERSION, record.error)
        self.assertEqual([r.manifest.id for r in started.incompatible()], ["future"])
        self.assertFalse(started.run_self_check("future")["ok"])

    def test_each_v2_call_needs_its_permission(self):
        api = self.api_for("bare", permissions=["commands"])
        calls = {"edit_project": lambda: api.run_command("marker.add", {"position_ms": 0, "name": "x"}),
                 "read_project": lambda: api.dry_run("marker.add", {"position_ms": 0, "name": "x"}),
                 "templates": lambda: api.templates.validate({}),
                 "model_providers": lambda: api.providers.list(),
                 "render": lambda: api.render.frame({}, 0, self.root / "x.png"),
                 "panel": lambda: api.add_panel("p", "P", lambda: None),
                 "media_import": lambda: api.import_media([str(self.root / "x.png")]),
                 "background_jobs": lambda: api.run_job(lambda c, p: None, lambda r: None),
                 "command_layer": lambda: api.register_command({"id": "bare.go"}),
                 "asset_library": lambda: api.asset_library.search("x"),
                 "network": lambda: api.secrets.get("key")}
        for permission, call in calls.items():
            with self.assertRaises(ExtensionError, msg=permission) as refused:
                call()
            self.assertIn(f"'{permission}'", str(refused.exception))
        with self.assertRaisesRegex(ExtensionError, "'media_import'"):
            api.check_media(self.root / "x.png")
        with self.assertRaisesRegex(ExtensionError, "'command_layer'"):
            api.register_fixture("bare", lambda: None)
        with self.assertRaisesRegex(ExtensionError, "'read_project'"):
            api.playhead_ms
        with self.assertRaises(ExtensionError):
            api.brand_kit()
        with self.assertRaises(ExtensionError):
            api.selected_clip_ids()
        self.assertTrue(api.app_version)  # Needs no permission.
        self.assertEqual(api.api_version, 2)

    def test_run_command_is_one_logged_undo_step_and_dry_run_changes_nothing(self):
        api = self.api_for("runner")
        editor = self.host.editor
        depth, markers = len(editor._undo), len(editor.project.markers)
        report = api.dry_run("marker.add", {"position_ms": 1000, "name": "Dry"})
        self.assertTrue(report["ok"], report)
        self.assertEqual(len(editor.project.markers), markers, "A dry run changes nothing")
        marker_id = api.run_command("marker.add", {"position_ms": 1000, "name": "Wet"})
        self.assertTrue(marker_id)
        self.assertEqual(len(editor.project.markers), markers + 1)
        self.assertEqual(len(editor._undo), depth + 1, "One undo step")
        self.assertEqual(editor.command_history[-1].source, "extension:runner")
        self.assertEqual(editor.command_history[-1].id, "marker.add")
        with self.assertRaises(ExtensionError) as refused:
            api.run_command("marker.add", {"position_ms": -5, "name": "Bad"})
        self.assertIn("position_ms", str(refused.exception))
        with self.assertRaises(ExtensionError):
            api.run_command("no.such.command", {})
        editor.undo()
        self.assertEqual(len(editor.project.markers), markers)

    def test_providers_list_choice_choose_make_and_consent_once(self):
        api = self.api_for("modeller")
        listed = {entry["id"]: entry for entry in api.providers.list()}
        self.assertIn("local", listed)
        self.assertFalse(listed["local"]["leaves_pc"])
        self.assertTrue(listed["ollama"]["configured"], "Needs no key")
        self.assertFalse(listed["openai"]["configured"], "No key stored")
        self.assertEqual(api.providers.choice("modeller")["provider"], "local", "Unset: Cutroom's local model")
        api.providers.choose("modeller", "ollama", model="qwen3:4b")
        self.assertEqual(api.providers.choice("modeller"), {"provider": "ollama", "model": "qwen3:4b",
                                                             "endpoint": "http://127.0.0.1:11434"})
        self.assertEqual(api.providers.choice("plan")["provider"], "local", "The app's own choice is separate")
        provider = api.providers.make("modeller")
        self.assertEqual(provider.id, "ollama")
        self.assertEqual(self.host.consent_asked, 0, "A provider that stays on the PC asks nothing")
        api.providers.choose("modeller", "openai", model="gpt-5-mini")
        self.host.consent_answer = False
        with self.assertRaises(ExtensionError) as refused:
            api.providers.make("modeller")
        self.assertIn("nothing was sent", str(refused.exception))
        self.host.consent_answer = True
        self.assertEqual(api.providers.make("modeller").id, "openai")
        api.providers.make("modeller")
        self.assertEqual(self.host.consent_asked, 2, "Asked once per refusal, then remembered by the app")
        with self.assertRaises(ExtensionError):
            api.providers.choose("modeller", "no-such-provider")
        self.assertTrue(hasattr(api.providers.make("plan"), "complete_json"), "The local model wrapper keeps the API")

    def test_a_paid_provider_from_make_is_held_to_the_videos_budget(self):
        """Architecture audit (17 Nov 2026): make() asked consent but had no budget guard. Now every paid request
        is checked against the open video's budget first (over it: stopped, nothing sent), and a host that cannot
        guard a budget refuses paid use."""
        from unittest import mock
        import ai_budget
        api = self.api_for("modeller")
        self.host.auto_edit.settings.set_key("openai", "sk-test")
        api.providers.choose("modeller", "openai", model="gpt-5-mini")
        provider = api.providers.make("modeller")
        self.assertIsInstance(provider, ai_budget.GuardedProvider)
        self.assertEqual(self.host.guarded, [("openai", "modeller")])
        ledger = ai_budget.VideoLedger(self.host.data_dir)
        ledger.set_budget(self.host.editor.project.id, 0.000001)  # Spent up: the next request could pass it.
        with mock.patch.object(type(provider._provider), "complete_json") as sent:
            with self.assertRaisesRegex(ai_budget.BudgetStop, "Nothing was sent"):
                provider.complete_json("system", "a prompt " * 50, {"type": "object"})
        sent.assert_not_called()
        api.providers.choose("modeller", "ollama", model="qwen3:4b")
        self.assertNotIsInstance(api.providers.make("modeller"), ai_budget.GuardedProvider, "On this PC: no budget")
        api.providers.choose("modeller", "openai", model="gpt-5-mini")
        with mock.patch.object(HostV2, "budget_guard", None):
            with self.assertRaisesRegex(ExtensionError, "budget.*nothing was sent"):
                api.providers.make("modeller")

    def test_a_vision_provider_off_this_pc_asks_the_frames_notice_apart(self):
        """Step 14: pictures for a vision model have their own one-time notice (WHAT_LEAVES_FRAMES); consent to send
        text does not cover frames."""
        api = self.api_for("modeller")
        self.host.auto_edit.settings.set_key("openai", "sk-test")
        api.providers.choose("modeller", "openai", model="gpt-5-mini")
        api.providers.make("modeller")
        self.assertEqual(getattr(self.host, "consent_kinds", []), ["text"])
        api.providers.choose("vision", "openai", model="gpt-5-mini")
        self.host.consent_answer = False
        with self.assertRaisesRegex(ExtensionError, "You did not allow sending frames to .*nothing was sent"):
            api.providers.make("vision")
        self.assertEqual(self.host.consent_kinds, ["text", "frames"])
        self.host.consent_answer = True
        self.assertEqual(api.providers.make("vision").id, "openai")
        api.providers.make("vision")
        self.assertEqual(self.host.consent_kinds, ["text", "frames", "frames"], "Remembered after a yes")

    def test_render_frame_makes_a_png_from_a_project_dict(self):
        from PySide6.QtGui import QImage
        from effects import Graphic
        from project import Editor, Project
        QApplication.instance() or QApplication([])  # Editable graphics rasterize through Qt.
        api = self.api_for("painter")
        project = Project.new()
        project.width, project.height, project.fps = 64, 36, 30
        editor = Editor(project)
        editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=64, height=36, color="#ff0000"),
                           "v1", 0, 1000, "Red")
        data = editor.project.to_dict()
        out = api.render.frame(data, 500, self.root / "frame.png", height=36)
        image = QImage(str(out))
        self.assertFalse(image.isNull())
        self.assertGreater(image.pixelColor(32, 18).red(), 200)
        self.assertEqual(data["width"], 64, "The dict is left as it was")
        with self.assertRaises(ExtensionError):
            api.render.frame({"format": "nonsense"}, 0, self.root / "no.png")

    def test_panels_jobs_import_data_settings_and_brand_kit(self):
        api = self.api_for("tools")
        api.add_panel("main", "Tools", lambda: None)
        self.assertEqual([(p[0], p[1], p[2]) for p in self.host.panels], [("tools", "main", "Tools")])
        with self.assertRaises(ExtensionError):
            api.add_panel("main", "Twice", lambda: None)
        with self.assertRaises(ExtensionError):
            api.add_panel("Bad Key", "Nope", lambda: None)
        api.show_panel("main")
        self.assertIn("show tools:main", self.host.messages)
        with self.assertRaises(ExtensionError):
            api.show_panel("other")
        results = []
        api.run_job(lambda cancel, progress: 21 * 2, results.append, label="Doubling")
        self.assertEqual((results, self.host.jobs), ([42], ["Doubling"]))
        failures = []
        api.run_job(lambda cancel, progress: 1 / 0, results.append, failures.append)
        self.assertIn("division", failures[0])
        self.assertEqual(api.import_media([self.root / "a.png", str(self.root / "b.png")]), ["source-0", "source-1"])
        self.assertEqual(self.host.imported, [str(self.root / "a.png"), str(self.root / "b.png")])
        self.assertEqual(api.data_dir, self.root / "data" / "extensions-data" / "tools")
        self.assertTrue(api.data_dir.is_dir())
        api.settings.set("colour", "#fff")
        api.settings["count"] = 3
        self.assertEqual(json.loads((api.data_dir / "settings.json").read_text(encoding="utf-8")),
                         {"colour": "#fff", "count": 3})
        with self.assertRaises(ExtensionError):
            api.settings.set("bad", object())
        self.assertEqual(api.brand_kit(), {"id": "kit", "name": "Test kit"})
        self.assertEqual(api.selected_clip_ids(), ["c1", "c2"])
        self.host.selection = []
        self.assertEqual(api.selected_clip_ids(), [], "No selection: an empty list, not an error")
        # A job's done() that fails disables the extension for the session, like a command.
        api.run_job(lambda cancel, progress: 1, lambda result: 1 / 0)
        self.assertIn("ZeroDivisionError", self.manager.records["tools"].error)
        self.assertEqual(self.manager.records["tools"].commands, [])
        # Disabling removes the panels from the host.
        self.manager.set_enabled("tools", False)
        self.assertEqual(self.host.panels, [])

    def test_install_update_keeps_data_and_remove_is_clean(self):
        from PySide6.QtWidgets import QWidget
        package = write_v2(self.root / "pkg" / "updater", "def activate(api):\n    api.settings.set('seen', api.app_version)\n"
                           "    api.add_panel('p', 'P', lambda: QWidget())\n    api.add_command('C', lambda: None)\n",
                           version="1.0.0")
        record = self.manager.install(package)
        self.assertEqual(record.manifest.version, "1.0.0")
        data = self.root / "data" / "extensions-data" / "updater"
        self.assertTrue((data / "settings.json").is_file())
        (data / "mine.txt").write_text("kept", encoding="utf-8")
        newer = write_v2(self.root / "pkg2" / "updater", "def activate(api):\n    api.add_command('C2', lambda: None)\n",
                         version="1.1.0")
        with self.assertRaises(ExtensionError):
            self.manager.install(newer)  # Not without replace.
        record = self.manager.install(newer, replace=True)
        self.assertEqual(record.manifest.version, "1.1.0")
        self.assertEqual([c[0] for c in record.commands], ["C2"])
        self.assertEqual(self.host.panels, [], "The old version's panel went with it")
        self.assertEqual((data / "mine.txt").read_text(encoding="utf-8"), "kept", "An update keeps the data folder")
        self.assertFalse((self.root / "data" / "extensions" / "updater" / "main.py").read_text().count("add_panel"))
        self.manager.remove("updater", keep_data=True)
        self.assertFalse((self.root / "data" / "extensions" / "updater").exists())
        self.assertTrue((data / "mine.txt").is_file(), "Kept on request")
        record = self.manager.install(package)
        self.manager.remove("updater")
        self.assertFalse(data.exists(), "Removed with the extension")
        self.assertEqual([p.name for p in (self.root / "data" / "extensions").iterdir()], ["extensions-state.json"])
        self.assertNotIn("updater", self.manager.records)

    def test_installing_a_second_extension_keeps_the_first_ones_state(self):
        """Found by the step 12 tests: install() re-read every record from its folder, so the first extension's
        menu commands, panels and (now) command-layer commands were forgotten by the manager when a second one was
        installed - its panel then outlived its removal."""
        first = self.manager.install(PANEL_DEMO)
        state = (["Show Panel Demo"], ["panel_demo.chapter"])
        self.assertEqual(([c[0] for c in first.commands], first.command_ids), state)
        self.manager.install(write_v2(self.root / "pkg" / "second",
                                      "def activate(api):\n    api.add_command('Two', lambda: None)\n"))
        record = self.manager.records["panel-demo"]
        self.assertIs(record, first, "The same record object")
        self.assertEqual(([c[0] for c in record.commands], record.command_ids), state)
        self.assertEqual([p[1] for p in self.host.panels], ["demo"])
        self.manager.remove("panel-demo")
        self.assertEqual(self.host.panels, [], "The panel went with the removal")
        self.assertNotIn("panel_demo.chapter", command_layer.REGISTRY)
        self.assertEqual([c[0] for c in self.manager.records["second"].commands], ["Two"])

    def test_self_check_runs_and_reports(self):
        record = self.manager.install(PANEL_DEMO)
        self.assertEqual(record.error, "", record.error)
        self.assertEqual([p[1] for p in self.host.panels], ["demo"])
        result = self.manager.run_self_check("panel-demo")
        self.assertTrue(result["ok"], result)
        self.assertIn("marker.add", result["detail"])
        self.assertEqual(record.command_ids, ["panel_demo.chapter"], "The example registers its own command")
        self.assertEqual(command_layer.get("panel_demo.chapter").method, "ext_panel_demo_chapter")
        self.manager.remove("panel-demo")
        self.assertNotIn("panel_demo.chapter", command_layer.REGISTRY)
        broken = write_v2(self.root / "pkg" / "broken-check", "def activate(api): pass\n\ndef self_check(api):\n"
                          "    raise RuntimeError('no good')\n", self_check=True)
        self.manager.install(broken)
        self.assertEqual(self.manager.run_self_check("broken-check"), {"ok": False, "error": "RuntimeError: no good"})
        plain = write_v2(self.root / "pkg" / "plain", "def activate(api): pass\n")
        self.manager.install(plain)
        self.assertTrue(self.manager.run_self_check("plain")["skipped"])
        self.assertFalse(self.manager.run_self_check("missing")["ok"])

    def test_v1_extension_keeps_its_surface(self):
        folder = write_extension(self.root / "pkg" / "old", "API = None\n\ndef activate(api):\n    global API\n    API = api\n")
        record = self.manager.install(folder)
        api = record.module.API
        self.assertEqual(api.api_version, 1)
        with self.assertRaises(ExtensionError):
            api.add_panel("p", "P", lambda: None)  # No v2 permission can be declared by a v1 manifest.


PROBE = '''
API = None


def mark(editor, position_ms, name="Probe"):
    """Adds a marker (a core command inside: one undo step)."""
    return editor.add_marker(position_ms, name)


def count(editor, kind="markers"):
    return len(editor.project.markers) if kind == "markers" else len(editor.project.clips)


def fixture():
    from command_fixtures import basic
    from project import Editor
    editor, refs = basic()
    refs["own"] = editor.add_marker(9000, "Own")
    return Editor(editor.project), refs


def activate(api):
    global API
    API = api
    api.register_fixture("probe", fixture)
    api.register_command({"id": "probe.mark", "title": "Add a probe marker",
                          "description": "Adds a marker where asked.",
                          "use_when": "Testing the extension command path.",
                          "params": [{"name": "position_ms", "type": "int", "required": True, "minimum": 0,
                                      "description": "Where, in ms."},
                                     {"name": "name", "type": "str", "default": "Probe",
                                      "description": "The marker's name."}],
                          "result": "the marker id", "goals": ["cutting"], "handler": mark,
                          "example": {"fixture": "probe", "args": {"position_ms": 1500}, "expect": "change"}})
    api.register_command({"id": "probe.count", "title": "Count things", "description": "Counts markers or clips.",
                          "use_when": "Testing a command that changes nothing.",
                          "params": [{"name": "kind", "type": "str", "default": "markers",
                                      "choices": ["markers", "clips"]}],
                          "result": "a number", "reversible": False, "handler": count,
                          "example": {"fixture": "probe", "args": {"kind": "clips"}, "expect": "same"}})
'''
KEEP_API = "API = None\n\ndef activate(api):\n    global API\n    API = api\n"


class ExtensionCommandLayerTests(unittest.TestCase):
    """API v2.1 (step 12): an extension's command-layer commands work at every dispatch site and go with the
    extension; register_command / register_fixture refusals; check_media, the asset library, secrets, the playhead."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext21-")
        self.root = Path(self.temporary.name)
        self.host = HostV2(self.root / "data")
        self.manager = ExtensionManager(self.root / "data" / "extensions", self.host)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for ident in list(self.manager.records):
            self.manager.deactivate(ident)  # No command of a test's extension outlives the test.
        self.temporary.cleanup()

    def api_for(self, ident, body=KEEP_API, permissions=None, **manifest):
        folder = write_v2(self.root / "pkg" / ident, body, **({"permissions": permissions} if permissions else {}),
                          **manifest)
        record = self.manager.install(folder)
        self.assertEqual(record.error, "", record.error)
        return record.module.API

    def test_registered_commands_work_everywhere_and_go_with_the_extension(self):
        import auto_plan
        import command_catalog
        import headless
        import recipes
        import self_test
        from command_fixtures import FIXTURES
        from project import Editor
        from project_store import load_project, save_new_project
        api = self.api_for("probe", PROBE, ["command_layer", "read_project", "edit_project"])
        record = self.manager.records["probe"]
        self.assertEqual((record.command_ids, record.fixtures), (["probe.mark", "probe.count"], ["probe"]))
        spec = command_layer.get("probe.mark")
        self.assertEqual((spec.method, spec.title, spec.goals, spec.reversible, spec.destructive),
                         ("ext_probe_mark", "Add a probe marker", ("cutting",), True, False))
        self.assertEqual([p.as_dict() for p in spec.params],
                         [{"name": "position_ms", "type": "int", "required": True, "minimum": 0,
                           "description": "Where, in ms."},
                          {"name": "name", "type": "str", "required": False, "default": "Probe",
                           "description": "The marker's name."}])
        self.assertEqual(spec.example, {"fixture": "probe", "args": {"position_ms": 1500}, "expect": "change"})
        self.assertEqual(Editor.ext_probe_mark.__name__, "ext_probe_mark")
        self.assertIs(Editor.ext_probe_mark.__command_spec__, spec)
        self.assertFalse(command_layer.get("probe.count").reversible)
        listed = {entry["id"] for entry in command_catalog.full_catalog()["commands"]}
        self.assertTrue({"probe.mark", "probe.count"} <= listed, "The session's catalog lists them")
        self.assertIn("probe.mark", [s.id for s in auto_plan.commands_for("clean_talk")], "Auto Edit may plan with it")
        # command_layer.run / dry_run and api.run_command: validated, recorded like a core command, one undo step.
        editor = self.host.editor
        markers, depth = len(editor.project.markers), len(editor._undo)
        preview = command_layer.dry_run(editor, "probe.mark", {"position_ms": 700})
        self.assertTrue(preview["ok"], preview)
        self.assertEqual(len(editor.project.markers), markers, "A dry run changes nothing")
        self.assertTrue(api.run_command("probe.mark", {"position_ms": 700, "name": "Here"}))
        self.assertEqual((len(editor.project.markers), len(editor._undo)), (markers + 1, depth + 1))
        last = editor.command_history[-1]
        self.assertEqual((last.id, last.source, last.args, last.changed),
                         ("probe.mark", "extension:probe", {"position_ms": 700, "name": "Here"}, True))
        with self.assertRaisesRegex(ExtensionError, "whole number"):
            api.run_command("probe.mark", {"position_ms": "soon"})
        with self.assertRaisesRegex(ExtensionError, "at least 0"):
            api.run_command("probe.mark", {"position_ms": -1})
        with self.assertRaisesRegex(ExtensionError, "one of markers, clips"):
            api.run_command("probe.count", {"kind": "tracks"})
        editor.undo()
        self.assertEqual(len(editor.project.markers), markers)
        self.assertEqual(command_layer.run(editor, "probe.count", {"kind": "clips"}), len(editor.project.clips))
        self.assertEqual(editor.command_history[-1].id, "probe.count")
        # Auto Edit's dry run, a headless run on a project file, a recipe: the same method, found by name.
        steps = [auto_plan.Step("probe.mark", {"position_ms": 3000, "name": "Planned"}, "a chapter", 0.9),
                 auto_plan.Step("probe.mark", {"position_ms": "late"}, "wrong", 0.9)]
        auto_plan.dry_run(editor.project, steps)
        self.assertEqual(steps[0].error, "")
        self.assertIn("whole number", steps[1].error)
        self.assertEqual(len(editor.project.markers), markers, "The dry run ran on a copy")
        saved = self.root / "probe.cutroom"
        save_new_project(editor.project, saved)
        report = headless.run_plan(saved, [{"cmd": "probe.mark", "args": {"position_ms": 100, "name": "Headless"}}],
                                   out_path=self.root / "out.cutroom")
        self.assertTrue(report["ok"], report)
        self.assertIn("Headless", [m.name for m in load_project(self.root / "out.cutroom").markers])
        depth = len(editor._undo)
        recipes.apply_steps(editor, [{"cmd": "probe.mark", "args": {"position_ms": 4000, "name": "Recipe"}},
                                     {"cmd": "probe.count", "args": {}}], label="Probe recipe")
        self.assertEqual((len(editor._undo), editor.project.markers[-1].name), (depth + 1, "Recipe"))
        editor.undo()
        # The Self-Test's check (run, validator, undo exact, redo) on the extension's own fixture.
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "selftest", parts={"extensions"})
        test.folder.mkdir(parents=True, exist_ok=True)
        test.pictures.mkdir(exist_ok=True)
        for command_id in ("probe.mark", "probe.count"):
            result = test.check_command(command_layer.get(command_id))
            self.assertEqual(result.status, "passed", (command_id, result.error))
        # Disabled: gone from the registry, the Editor and the fixtures; enabled again: back; removed: gone.
        self.manager.set_enabled("probe", False)
        self.assertNotIn("probe.mark", command_layer.REGISTRY)
        self.assertFalse(hasattr(Editor, "ext_probe_mark"))
        self.assertNotIn("probe", FIXTURES)
        self.assertEqual((record.command_ids, record.fixtures), ([], []))
        with self.assertRaisesRegex(command_layer.CommandError, "Unknown command"):
            command_layer.run(editor, "probe.mark", {"position_ms": 1})
        self.manager.set_enabled("probe", True)
        self.assertIn("probe.mark", command_layer.REGISTRY)
        self.assertIn("probe", FIXTURES)
        self.manager.remove("probe")
        self.assertNotIn("probe.count", command_layer.REGISTRY)
        self.assertFalse(hasattr(Editor, "ext_probe_count"))
        self.assertNotIn("probe", FIXTURES)
        # The catalog written to a folder without the extension never lists its commands.
        command_catalog.write_catalog(self.root / "catalog")
        written = json.loads((self.root / "catalog" / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual([c["id"] for c in written["commands"] if c["id"].startswith("probe.")], [])
        self.assertNotIn("probe.mark", (self.root / "catalog" / "catalog.md").read_text(encoding="utf-8"))

    def test_register_command_and_fixture_refusals_are_sentences(self):
        from project import Editor
        api = self.api_for("probe", permissions=["command_layer", "read_project"])
        good = {"id": "probe.go", "title": "Go there", "description": "Goes somewhere.", "use_when": "Testing.",
                "params": [{"name": "where", "type": "str"}], "result": "nothing",
                "handler": lambda editor, where: None}

        def refused(words, **changes):
            with self.assertRaises(ExtensionError, msg=str(changes)) as refusal:
                api.register_command({**good, **changes})
            self.assertIn(words, str(refusal.exception))
        refused("'probe.<verb>'", id="other.go")
        refused("'probe.<verb>'", id="probe.Go")
        refused("'probe.<verb>'", id="marker.add")
        refused("'probe.<verb>'", id=None)
        refused("'handler'", handler=None)
        refused("does not accept the parameter(s) where", handler=lambda editor: None)
        refused("requires extra", handler=lambda editor, where, extra: None)
        refused("takes the editor", handler=lambda **kwargs: None)
        refused("unknown field(s) colour", colour="red")
        refused("'title'", title="")
        refused("'description'", description="x")
        refused("the types are", params=[{"name": "where", "type": "text"}])
        refused("listed twice", params=[{"name": "where"}, {"name": "where"}])
        refused("unknown field(s) kind", params=[{"name": "where", "kind": "str"}])
        refused("must be a number", params=[{"name": "where", "minimum": "low"}])
        refused("'example'", example={"args": "x"})
        refused("'example'", example={"args": {}, "expect": "maybe"})
        refused("'reversible' must be true or false", reversible="yes")
        refused("'goals' is a list", goals="cutting")
        with self.assertRaisesRegex(ExtensionError, "needs a dict"):
            api.register_command("probe.go")
        self.assertNotIn("probe.go", command_layer.REGISTRY, "A refused registration leaves nothing behind")
        self.assertEqual(self.manager.records["probe"].command_ids, [])
        api.register_command({**good, "handler": lambda editor, **kwargs: None})  # **kwargs takes every param.
        refused("registered 'probe.go' already")
        self.assertEqual(self.manager.records["probe"].command_ids, ["probe.go"])
        owned = command_layer.get("probe.go")
        # Another extension cannot take the id, even with the same command_prefix; its activation fails and
        # leaves nothing behind.
        taker = ("API = api\n    api.register_command({'id': 'probe.go', 'title': 'Mine', "
                 "'description': 'Takes the id.', 'use_when': 'Never.', 'handler': lambda editor: None})")
        other = write_v2(self.root / "pkg" / "other", KEEP_API.replace("API = api", taker),
                         permissions=["command_layer"], command_prefix="probe")
        record = self.manager.install(other)
        self.assertIn("registered already", record.error)
        self.assertEqual(record.command_ids, [])
        self.assertIs(command_layer.get("probe.go"), owned, "The first owner keeps it")
        self.assertEqual(self.manager.records["probe"].command_ids, ["probe.go"])
        # The same extension through a second manager (a window closed and another opened in one process, the
        # Self-Test's host) replaces its own earlier registration; the old manager's release leaves the new alone.
        again = ExtensionManager(self.root / "data" / "extensions", self.host)
        again.activate_enabled()
        self.assertEqual(again.records["probe"].error, "", again.records["probe"].error)
        again.records["probe"].module.API.register_command(good)
        self.assertIsNot(command_layer.get("probe.go"), owned, "Replaced by the same extension's new registration")
        self.manager.deactivate("probe")
        self.assertIn("probe.go", command_layer.REGISTRY, "The newer registration stays")
        again.deactivate("probe")
        self.assertNotIn("probe.go", command_layer.REGISTRY)
        self.assertFalse(hasattr(Editor, "ext_probe_go"))
        # Fixtures: the extension's name or a suffix of it, callable, not taken.
        with self.assertRaisesRegex(ExtensionError, "'probe' or 'probe-<suffix>'"):
            api.register_fixture("basic", lambda: None)
        with self.assertRaisesRegex(ExtensionError, "callable"):
            api.register_fixture("probe-x", "nope")
        api.register_fixture("probe-x", lambda: None)
        with self.assertRaisesRegex(ExtensionError, "exists already"):
            api.register_fixture("probe-x", lambda: None)
        self.assertEqual(self.manager.records["probe"].fixtures, ["probe-x"])

    def test_a_failed_menu_command_disables_the_extension_commands_for_the_session(self):
        body = PROBE + "    api.add_command('Break', lambda: 1 / 0)\n"
        self.api_for("probe", body, ["commands", "command_layer", "read_project", "edit_project"])
        record = self.manager.records["probe"]
        _title, callback, _shortcut = record.commands[0]
        self.assertFalse(self.manager.run_command("probe", callback))
        self.assertIn("ZeroDivisionError", record.error)
        self.assertEqual((record.commands, record.command_ids), ([], []))
        self.assertNotIn("probe.mark", command_layer.REGISTRY, "No plan runs a broken extension's commands")

    def test_check_media_asset_library_secrets_and_playhead(self):
        from PySide6.QtGui import QColor, QImage
        api = self.api_for("hub", permissions=["read_project", "media_import", "asset_library", "network"])
        picture = self.root / "pic.png"
        image = QImage(16, 9, QImage.Format.Format_RGB32)
        image.fill(QColor("#2040a0"))
        image.save(str(picture))
        # check_media: the host's content policy, cached per file.
        self.assertEqual(api.check_media(picture), {"status": "ok", "score": 0.05})
        self.host.score = 0.97
        blocked = self.root / "blocked.png"
        image.save(str(blocked))
        self.assertEqual(api.check_media(str(blocked))["status"], "blocked")
        self.assertEqual(api.check_media(picture)["status"], "ok", "Cached per file: the first verdict stands")
        with self.assertRaisesRegex(ExtensionError, "no file"):
            api.check_media(self.root / "missing.png")
        with self.assertRaisesRegex(ExtensionError, "file path"):
            api.check_media(5)
        # The asset library of the host's data folder, with the step 12 provenance fields.
        library = api.asset_library
        record = library.add(picture, "image", name="Blue card", tags=["card"],
                             provenance={"source": "Pexels", "author": "Jane", "license": "Pexels License",
                                         "credit": "Photo by Jane on Pexels", "use": "commercial", "source_id": "77"})
        self.assertEqual((record["provenance"]["credit"], record["provenance"]["licence_url"]),
                         ("Photo by Jane on Pexels", ""))
        self.assertEqual(library.path(record["id"]).parent, self.root / "data" / "library" / "images")
        self.assertTrue(library.path(record["id"]).is_file())
        self.assertEqual([e["id"] for e in library.search("jane card", kinds=["image"])], [record["id"]])
        self.assertEqual(library.search("jane", kinds="lut"), [])
        self.assertEqual(library.get(record["id"])["name"], "Blue card")
        smaller = library.derive_image(record["id"], size=(8, 4))
        tinted = library.recolor_image(record["id"], "#ff0000", name="Red card")
        self.assertEqual((smaller["derived_from"], tinted["name"]), (record["id"], "Red card"))
        svg = self.root / "dot.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
                       '<circle cx="5" cy="5" r="4"/></svg>', encoding="utf-8")
        icon = library.add(svg, "icon")
        png = library.recolor_icon(icon["id"], "#00ff00", 32)
        self.assertEqual(QImage(str(library.path(png["id"]))).width(), 32)
        library.remove(tinted["id"])
        for call, words in ((lambda: library.get(tinted["id"]), "no longer"),
                            (lambda: library.path("nope"), "no longer"),
                            (lambda: library.add(picture, "photo"), "Unknown asset kind"),
                            (lambda: library.search("x", kinds=["photo"]), "Unknown asset kind"),
                            (lambda: library.recolor_icon(record["id"], "#00ff00", 32), "SVG icon"),
                            (lambda: library.recolor_image(record["id"], "red"), "#RRGGBB"),
                            (lambda: library.derive_image(record["id"]), "crop"),
                            (lambda: library.add(picture, "image", provenance="CC0"), "provenance is a dict"),
                            (lambda: library.add(self.root / "missing.png", "image"), "missing")):
            with self.assertRaisesRegex(ExtensionError, words):
                call()
        # Secrets: DPAPI-protected, never plain in the file, "" removes, a bad name or value is refused.
        self.assertEqual(api.secrets.get("pexels_key"), "")
        api.secrets.set("pexels_key", "  abc123  ")
        self.assertEqual(api.secrets.get("pexels_key"), "abc123")
        stored = (api.data_dir / "secrets.json").read_text(encoding="utf-8")
        self.assertNotIn("abc123", stored)
        self.assertIn("pexels_key", stored)
        self.assertEqual(api.secrets.names(), ["pexels_key"])
        api.secrets.set("pexels_key", "")
        self.assertEqual((api.secrets.get("pexels_key"), api.secrets.names()), ("", []))
        with self.assertRaisesRegex(ExtensionError, "short identifier"):
            api.secrets.set("not a name!", "x")
        with self.assertRaisesRegex(ExtensionError, "text"):
            api.secrets.set("key", 5)
        # A value this account cannot unprotect (here: not a DPAPI blob at all) is a clear refusal, not a crash.
        (api.data_dir / "secrets.json").write_text(json.dumps({"key": base64.b64encode(b"not-dpapi").decode("ascii")}),
                                                   encoding="utf-8")
        with self.assertRaisesRegex(ExtensionError, "could not be read"):
            api.secrets.get("key")
        # The playhead: the host's, or 0 on a host without a timeline.
        self.assertEqual(api.playhead_ms, 2500)
        self.host.playhead_ms = None
        self.assertEqual(api.playhead_ms, 0)
        # Removed with the extension: the secrets go with the data folder, the library stays (it is the app's).
        self.manager.remove("hub")
        self.assertFalse((self.root / "data" / "extensions-data" / "hub").exists())
        self.assertTrue(self.host.asset_library().get(record["id"]))


def sine_wav(path, seconds=1.0, rate=48000, level=0.3):
    """A mono 440 Hz tone as a 16-bit WAV, written without FFmpeg."""
    import math
    import struct
    import wave
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(rate)
        sound.writeframes(b"".join(struct.pack("<h", int(level * 32767 * math.sin(2 * math.pi * 440 * n / rate)))
                                   for n in range(int(seconds * rate))))
    return path


PUBLISHER = ["read_project", "render", "network", "publishing", "background_jobs"]


class ExtensionPublishingApiTests(unittest.TestCase):
    """API v2.2 (step 13, docs/PUBLISHING.md section 1) on a test host: the publishing permission, each call's
    permission, export through Export Media's own work (settings, refusals, cancel, the final content check), the
    loudness of a file, the open sequence's markers / shape / transcript / caption texts, Vidu's spelling flags, a
    frame of the open project, open_url; and the Self-Test's host answering the same calls headlessly."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])  # Graphics rasterize through Qt.

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext22-")
        self.root = Path(self.temporary.name)
        self.host = HostV2(self.root / "data")
        self.manager = ExtensionManager(self.root / "data" / "extensions", self.host)
        self.addCleanup(self.temporary.cleanup)

    def api_for(self, ident="publisher", permissions=PUBLISHER):
        folder = write_v2(self.root / "pkg" / ident, KEEP_API, permissions=list(permissions))
        record = self.manager.install(folder)
        self.assertEqual(record.error, "", record.error)
        return record.module.API

    def small_project(self):
        """The host's project: 64 x 36 at 30 fps for one second - red for the first half, blue for the second - with
        a tone on A1."""
        from effects import Graphic
        from media_engine import probe_media
        editor = self.host.editor
        editor.set_sequence_settings(width=64, height=36, fps=30)
        for start, colour in ((0, "#ff0000"), (500, "#0000ff")):
            editor.add_graphic(Graphic(kind="rectangle", text="", x=0, y=0, width=64, height=36, color=colour),
                               "v1", start, 500, colour)
        tone = editor.add_source(probe_media(sine_wav(self.root / "tone.wav")))
        editor.add_clip(tone, "a1", 0, 0, 1000)
        return editor

    def test_the_publishing_permission_is_real_and_each_v22_call_needs_its_permission(self):
        self.assertNotIn("reserved", PERMISSIONS["publishing"])
        self.assertIn("nothing is sent before Upload", PERMISSIONS["publishing"])
        self.assertEqual(permission_lines(["publishing"]), [f"publishing: {PERMISSIONS['publishing']}"])
        declared = write_v2(self.root / "pkg" / "declares", "def activate(api): pass\n", permissions=["publishing"])
        self.assertEqual(read_manifest(declared).permissions, ("publishing",))
        api = self.api_for("bare", permissions=["commands"])
        calls = {"render": (lambda: api.export({}, self.root / "x.mp4"),
                            lambda: api.analyze_loudness(self.root / "x.wav"),
                            lambda: api.frame(0, self.root / "x.png")),
                 "read_project": (api.markers, api.sequence, api.transcript, api.caption_texts,
                                  lambda: api.spelling_flags(["x"])),
                 "network": (lambda: api.open_url("https://example.com/"),)}
        for permission, group in calls.items():
            for call in group:
                with self.assertRaises(ExtensionError, msg=permission) as refused:
                    call()
                self.assertIn(f"'{permission}'", str(refused.exception))
        self.assertEqual(self.host.exports + self.host.opened, [], "Nothing reached the host")

    def test_export_runs_export_medias_work_with_its_settings_refusals_cancel_and_final_check(self):
        import threading
        from media_engine import probe_media
        self.small_project()
        api = self.api_for()
        progress = []
        out = api.export({"width": 64, "height": 36, "quality": "Small File"}, self.root / "out" / "small.mp4",
                         progress.append)
        self.assertEqual(out, self.root / "out" / "small.mp4")
        probe = probe_media(out)
        self.assertEqual((probe.width, probe.height, probe.has_audio), (64, 36, True))
        self.assertAlmostEqual(probe.duration_ms, 1000, delta=80)
        self.assertTrue(all(0 <= value <= 100 for value in progress), progress)
        self.assertEqual(self.host.exports[-1], {"quality": "Small File", "width": 64, "height": 36, "codec": "h264",
                                                 "range": "all", "reference": False, "watermark": False,
                                                 "overwrite": False}, "Export Media's values; fast by default")
        # The loudness of the export (EBU R128): the tone is there; a picture has no sound to measure.
        loudness = api.analyze_loudness(out)
        self.assertEqual(loudness["unit"], "EBU R128")
        self.assertTrue(-40 < loudness["integrated_lufs"] < 0, loudness)
        self.assertEqual(set(loudness), {"integrated_lufs", "threshold_lufs", "loudness_range_lu", "peak_dbfs", "unit"})
        with self.assertRaisesRegex(ExtensionError, "no audio stream"):
            api.analyze_loudness(api.frame(0, self.root / "still.png", height=36))
        with self.assertRaisesRegex(ExtensionError, "no file"):
            api.analyze_loudness(self.root / "missing.wav")
        # A target fills size, quality and codec; its values can be overridden; the In / Out window; Reference.
        self.host.editor.set_timeline_range(200, 700)
        vertical = api.export({"target": "Vertical 1080x1920 (Shorts / Reels / TikTok)", "width": 36, "height": 64,
                               "range": "in-out", "fast": False}, self.root / "out" / "vertical.mp4")
        probe = probe_media(vertical)
        self.assertEqual((probe.width, probe.height), (36, 64))
        self.assertAlmostEqual(probe.duration_ms, 500, delta=80)
        self.assertEqual({key: self.host.exports[-1][key] for key in ("quality", "codec", "range", "reference")},
                         {"quality": "High", "codec": "h264", "range": "in-out", "reference": True})
        api.export({"target": "Small review copy 720p"}, self.root / "out" / "review.mp4")
        self.assertEqual({key: self.host.exports[-1][key] for key in ("width", "height", "quality")},
                         {"width": 1280, "height": 720, "quality": "Small File"})
        sound = api.export({"codec": "wav"}, self.root / "out" / "mix.wav")
        self.assertFalse(probe_media(sound).has_video, "A sound format exports the sound only")
        # Refusals are sentences, before anything renders.
        exports = len(self.host.exports)
        folder = self.root / "out" / "folder.mp4"
        folder.mkdir()
        for settings, words in (({"target": "Cinema"}, "not one of Export Media's"),
                                ({"width": 64}, "both width and height"),
                                ({"width": 63, "height": 36}, "even whole numbers"),
                                ({"quality": "Best"}, "quality is one of"),
                                ({"codec": "vp9"}, "codec is one of"),
                                ({"fps": 29.97}, "not a frame rate"),
                                ({"range": "some"}, "range is"),
                                ({"fast": "yes"}, "'fast' is true or false"),
                                ({"colour": "red"}, "unknown setting"),
                                ("1080p", "dict of settings")):
            with self.assertRaisesRegex(ExtensionError, words, msg=str(settings)):
                api.export(settings, self.root / "out" / "refused.mp4")
        for call, words in ((lambda: api.export({"codec": "prores422hq"}, self.root / "out" / "master.mp4"),
                             r"\.mov file"),
                            (lambda: api.export({}, out), "overwrite"),
                            (lambda: api.export({}, folder), "a folder"),
                            (lambda: api.export({}, self.root / "out" / "p.mp4", progress=5), "progress"),
                            (lambda: api.export({}, self.root / "out" / "c.mp4", cancel=True), "cancel"),
                            (lambda: api.export({}, 42), "output file path")):
            with self.assertRaisesRegex(ExtensionError, words):
                call()
        self.assertEqual(len(self.host.exports), exports, "No refused export reached the host")
        self.assertFalse((self.root / "out" / "refused.mp4").exists())
        replaced = api.export({"width": 64, "height": 36, "overwrite": True}, out)
        self.assertEqual(probe_media(replaced).width, 64, "overwrite: True replaces the earlier file")
        # Cancelled: nothing written, an ExtensionError with the engine's sentence.
        cancelled = threading.Event()
        cancelled.set()
        with self.assertRaisesRegex(ExtensionError, "cancelled"):
            api.export({"width": 64, "height": 36}, self.root / "out" / "cancelled.mp4", cancel=cancelled)
        self.assertFalse((self.root / "out" / "cancelled.mp4").exists())
        # The content policy's final check: a blocked export is refused with its sentence and its file removed.
        self.host.score = 0.99
        blocked = self.root / "out" / "blocked.mp4"
        with self.assertRaisesRegex(ExtensionError, "content check found nude or sexually explicit content"):
            api.export({"width": 64, "height": 36}, blocked)
        self.assertFalse(blocked.exists(), "The blocked export's file is removed")

    def test_markers_sequence_transcript_captions_and_spelling_flags_read_the_open_project(self):
        from effects import Graphic
        from project import Source
        editor = self.host.editor
        editor.set_sequence_settings(width=1080, height=1920, fps="30000/1001", name="Launch")
        talk = Source(id="talk", path=str(self.root / "talk.mp4"), name="talk.mp4", media_type="Video",
                      duration_ms=120000, has_video=True, has_audio=True, width=1080, height=1920, fps=30)
        talk.transcript = [[0, 2000, "Welcome to the launch."], [2000, 4000, "Mohammad Ali Jinah said hello."],
                           [50000, 52000, "Not on the timeline."]]
        editor.add_source(talk)
        editor.add_clip("talk", "v1", 0, 0, 10000)
        for position, name in ((9000, "Questions"), (0, "Intro"), (4000, "Demo")):
            editor.add_marker(position, name)
        captions = editor.add_track("Video")
        editor.rename_track(captions, "Captions")
        editor.add_graphic(Graphic(kind="text", text="Mohammad Ali Jinah\nsaid hello"), captions, 2000, 2000, "Two")
        editor.add_graphic(Graphic(kind="text", text="Welcome, JINAH fans"), captions, 0, 2000, "One")
        editor.add_graphic(Graphic(kind="text", text="Not a caption Jinah"), "v2", 0, 1000, "Title")
        editor.set_timeline_range(1000, 8000)
        api = self.api_for()
        point = {"color": "purple", "duration_ms": 0, "comment": ""}  # Markers made without the row 25 values.
        self.assertEqual(api.markers(), [{"position_ms": 0, "name": "Intro", **point},
                                         {"position_ms": 4000, "name": "Demo", **point},
                                         {"position_ms": 9000, "name": "Questions", **point}], "By time")
        self.assertEqual(api.sequence(), {"name": "Sequence 1", "width": 1080, "height": 1920, "fps": 29.97,
                                          "duration_ms": 10000, "in_ms": 1000, "out_ms": 8000})
        editor.set_timeline_range(0, None)
        self.assertEqual((api.sequence()["in_ms"], api.sequence()["out_ms"]), (0, 10000), "No Out point: the length")
        texts = [cue["text"] for cue in api.caption_texts()]
        self.assertEqual(api.caption_texts(), [{"start_ms": 0, "end_ms": 2000, "text": "Welcome, JINAH fans"},
                                               {"start_ms": 2000, "end_ms": 4000,
                                                "text": "Mohammad Ali Jinah\nsaid hello"}], "Caption tracks only")
        transcript = api.transcript()
        self.assertEqual(transcript.splitlines(), ["[0.00-2.00] Welcome to the launch.",
                                                   "[2.00-4.00] Mohammad Ali Jinah said hello."])
        self.assertEqual(api.transcript(max_chars=40).splitlines(), transcript.splitlines()[:1], "The start of it")
        for bad in (0, "many", True, 10 ** 6):
            with self.assertRaisesRegex(ExtensionError, "max_chars"):
                api.transcript(max_chars=bad)
        # Spelling flags: Vidu's memory, whole words in any case, the longest phrase as one flag.
        self.assertEqual(api.spelling_flags(texts), [], "Nothing remembered yet: no flags")
        self.host.memory.remember_spelling("Jinah", "Jinnah")
        self.host.memory.remember_spelling("Mohammad Ali Jinah", "Muhammad Ali Jinnah")
        texts.append("Jinnah is right here; Jinahs is another word.")
        self.assertEqual(api.spelling_flags(texts), [
            {"text": texts[0], "wrong": "JINAH", "right": "Jinnah"},
            {"text": texts[1], "wrong": "Mohammad Ali Jinah", "right": "Muhammad Ali Jinnah"}])
        self.assertEqual(api.spelling_flags("Jinah and jinah"), [{"text": "Jinah and jinah", "wrong": "Jinah",
                                                                   "right": "Jinnah"},
                                                                  {"text": "Jinah and jinah", "wrong": "jinah",
                                                                   "right": "Jinnah"}])
        with self.assertRaisesRegex(ExtensionError, "list of texts"):
            api.spelling_flags([1])
        self.host.spelling_flags = None
        self.assertEqual(api.spelling_flags(texts), [], "A host without Vidu: no flags, no error")

    def test_frame_of_the_open_project_and_open_url(self):
        from PySide6.QtGui import QImage
        self.small_project()
        api = self.api_for()
        first = QImage(str(api.frame(100, self.root / "frames" / "first.png", height=36)))
        self.assertEqual(first.height(), 36)
        self.assertGreater(first.pixelColor(32, 18).red(), 200)
        last = QImage(str(api.frame(60000, self.root / "frames" / "last.png", height=36)))
        self.assertGreater(last.pixelColor(32, 18).blue(), 200, "Past the end: the last frame")
        for call, words in ((lambda: api.frame(-1, self.root / "x.png"), "at_ms"),
                            (lambda: api.frame(1.5, self.root / "x.png"), "at_ms"),
                            (lambda: api.frame(0, self.root / "x.png", height=8), "height"),
                            (lambda: api.frame(0, self.root / "x.jpg"), "PNG")):
            with self.assertRaisesRegex(ExtensionError, words):
                call()
        sign_in = "https://accounts.google.com/o/oauth2/v2/auth?client_id=x&redirect_uri=http://127.0.0.1:8765/"
        api.open_url(sign_in)
        api.open_url("http://127.0.0.1:8765/done")
        self.assertEqual(self.host.opened, [sign_in, "http://127.0.0.1:8765/done"])
        for bad in ("file:///C:/Windows/notepad.exe", "javascript:alert(1)", "ftp://example.com/", "example.com",
                    "https://exa mple.com/", "https://", "", 5):
            with self.assertRaises(ExtensionError, msg=repr(bad)):
                api.open_url(bad)
        self.assertEqual(len(self.host.opened), 2, "A refused address never reaches the host")

    def test_the_self_test_host_answers_the_publishing_calls_headlessly(self):
        from PySide6.QtGui import QImage
        import self_test
        from media_engine import probe_media
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "selftest-data")
        host = self_test._ExtensionHost(test)
        manager = ExtensionManager(host.data_dir / "extensions", host)
        record = manager.install(write_v2(self.root / "pkg" / "publisher", KEEP_API, permissions=PUBLISHER))
        self.assertEqual(record.error, "", record.error)
        api = record.module.API
        self.assertEqual(api.markers(), [{"position_ms": 5000, "name": "Chapter 1", "color": "purple",
                                          "duration_ms": 0, "comment": ""}])
        self.assertEqual(api.sequence(), {"name": "Sequence 1", "width": 1920, "height": 1080, "fps": 30.0,
                                          "duration_ms": 20000, "in_ms": 0, "out_ms": 20000})
        self.assertEqual((api.transcript(), api.caption_texts()), ("", []))
        self.assertEqual(api.spelling_flags(["Jinah"]), [], "The Self-Test never reads the owner's Vidu memory")
        api.open_url("https://www.youtube.com/")
        self.assertEqual(host.opened_urls, ["https://www.youtube.com/"], "Recorded, no browser")
        picture = QImage(str(api.frame(1500, api.data_dir / "thumb.png", height=90)))
        self.assertEqual(picture.height(), 90)
        host.editor.set_timeline_range(1000, 1500)  # Half a second of the fixture keeps the export short.
        out = api.export({"width": 320, "height": 180, "range": "in-out"}, api.data_dir / "package" / "video.mp4")
        probe = probe_media(out)
        self.assertEqual((probe.width, probe.height, probe.has_audio), (320, 180, True))
        self.assertAlmostEqual(probe.duration_ms, 500, delta=80)
        self.assertTrue(out.is_relative_to(test.folder), "Inside this run's own folder")
        manager.remove("publisher")


def _vision_ready() -> bool:
    import shutil as _shutil
    import tracking
    return bool(_shutil.which("ffmpeg") and _shutil.which("ffprobe") and tracking.available())


@unittest.skipUnless(_vision_ready(), "FFmpeg, ffprobe and OpenCV are needed")
class ExtensionVisionApiTests(unittest.TestCase):
    """API v2.3 (step 14, docs/PHASE_B_VISION.md section 5): api.thumbnail_scores (read_project) - the core's
    vision.thumbnail_scores through the host - on a test host and on the Self-Test's."""

    @classmethod
    def setUpClass(cls):
        import subprocess
        cls.app = QApplication.instance() or QApplication([])
        cls.media = tempfile.TemporaryDirectory(prefix="cutroom-ext23-media-")
        cls.video = Path(cls.media.name) / "pattern.mp4"
        subprocess.run([shutil.which("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=640x360:rate=30:duration=4", "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", str(cls.video)], check=True, capture_output=True, timeout=60,
                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)

    @classmethod
    def tearDownClass(cls):
        cls.media.cleanup()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext23-")
        self.root = Path(self.temporary.name)
        self.host = HostV2(self.root / "data")
        self.manager = ExtensionManager(self.root / "data" / "extensions", self.host)
        self.addCleanup(self.temporary.cleanup)

    def api_for(self, ident="thumbs", permissions=("read_project",)):
        record = self.manager.install(write_v2(self.root / "pkg" / ident, KEEP_API, permissions=list(permissions)))
        self.assertEqual(record.error, "", record.error)
        return record.module.API

    def test_thumbnail_scores_give_the_best_frames_of_the_open_project(self):
        from media_engine import probe_media
        api = self.api_for()
        self.assertEqual(api.thumbnail_scores(), [], "An empty timeline has no frames to score")
        editor = self.host.editor
        editor.set_sequence_settings(width=640, height=360, fps=30)
        editor.add_clip(editor.add_source(probe_media(self.video)), "v1", 0, 0, 4000)
        picks = api.thumbnail_scores(2)
        self.assertEqual(len(picks), 2)
        for pick in picks:
            self.assertEqual(set(pick), {"ms", "score", "why"})
            self.assertIsInstance(pick["ms"], int)
            self.assertTrue(0 <= pick["ms"] < 4000, pick)
            self.assertTrue(0.5 < pick["score"] <= 1.0, pick)
            self.assertTrue(pick["why"].startswith("Sharp, well exposed"), pick)
        self.assertGreaterEqual(picks[0]["score"], picks[1]["score"], "Best first")
        self.assertGreaterEqual(abs(picks[0]["ms"] - picks[1]["ms"]), 1000, "Spaced apart")
        self.assertTrue((self.host.data_dir / "vision" / "thumbs").is_dir(), "The host's own caches")
        self.assertLessEqual(len(api.thumbnail_scores()), 6)
        for bad in (0, 25, 1.5, True, "6"):
            with self.assertRaisesRegex(ExtensionError, "count is a whole number from 1 to 24", msg=repr(bad)):
                api.thumbnail_scores(bad)

    def test_thumbnail_scores_need_read_project_and_a_host_that_has_them(self):
        bare = self.api_for("bare", permissions=("commands",))
        with self.assertRaisesRegex(ExtensionError, "'read_project'"):
            bare.thumbnail_scores()
        api = self.api_for()
        self.host.thumbnail_scores = None
        with self.assertRaisesRegex(ExtensionError, "does not provide 'thumbnail_scores'"):
            api.thumbnail_scores()

        def refuses(_count):
            raise ValueError("The timeline is not valid for preview.")
        self.host.thumbnail_scores = refuses
        with self.assertRaisesRegex(ExtensionError, "not valid for preview"):
            api.thumbnail_scores()

    def test_the_self_test_host_scores_its_fixture_with_its_own_caches(self):
        import self_test
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "selftest-data")
        host = self_test._ExtensionHost(test)
        manager = ExtensionManager(host.data_dir / "extensions", host)
        record = manager.install(write_v2(self.root / "pkg" / "thumbs", KEEP_API, permissions=["read_project"]))
        self.assertEqual(record.error, "", record.error)
        (pick,) = record.module.API.thumbnail_scores(1)
        self.assertTrue(0 <= pick["ms"] < host.editor.project.duration_ms, pick)
        self.assertTrue((host.data_dir / "vision").is_relative_to(test.folder), "Inside this run's own folder")
        self.assertTrue((host.data_dir / "vision" / "frames").is_dir())
        manager.remove("thumbs")


def make_skill(root, ident="probe-skill", text="", examples=None, **manifest):
    """A small valid skill folder (skills.write_skill): one documentary example plan on the basic fixture."""
    import skills
    data = {"id": ident, "name": "Probe skill", "description": "Marks the hook of a documentary.",
            "goals": ["documentary"], "languages": ["en"], "version": "1.0", "cutroom_versions": ">=0.1",
            "requires": ["marker.add"], "use_when": "Testing the skills API.", "author": "Tests"} | manifest
    if examples is None:
        examples = [{"goal": "documentary", "summary": "Mark the hook.", "fixture": "basic",
                     "steps": [{"cmd": "marker.add", "args": {"position_ms": 1000, "name": "Hook"},
                                "reason": "The hook comes first."}]}]
    return skills.write_skill(Path(root) / ident, data, text or "# Probe\n\n## When to use\nTests.\n\n"
                              "## Instructions\nMark the hook.\n", examples=examples)


class ExtensionSkillsApiTests(unittest.TestCase):
    """API v2.4 (step 15, docs/PHASE_C_SKILLS.md section 1): the permission "skills" made real - api.skills.install
    (a folder or a .zip, through the store's own checks), list() and remove(id) of the skills the extension
    installed - on a test host's library and on the Self-Test's."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext24-")
        self.root = Path(self.temporary.name)
        self.host = HostV2(self.root / "data")
        self.manager = ExtensionManager(self.root / "data" / "extensions", self.host)
        self.addCleanup(self.temporary.cleanup)

    def api_for(self, ident="skiller", permissions=("skills",)):
        record = self.manager.install(write_v2(self.root / "pkg" / ident, KEEP_API, permissions=list(permissions)))
        self.assertEqual(record.error, "", record.error)
        return record.module.API

    def test_the_skills_permission_is_real_and_each_call_needs_it(self):
        self.assertNotIn("reserved", PERMISSIONS["skills"])
        self.assertIn("no code", PERMISSIONS["skills"])
        folder = make_skill(self.root / "skills")
        bare = self.api_for("bare", permissions=("commands",))
        for call in (bare.skills.list, lambda: bare.skills.install(folder), lambda: bare.skills.remove("probe-skill")):
            with self.assertRaisesRegex(ExtensionError, "'skills'"):
                call()
        self.assertEqual(self.host.skill_store().list(), [], "Nothing was installed without the permission")
        api = self.api_for()
        self.host.skill_store = None
        with self.assertRaisesRegex(ExtensionError, "does not provide 'skill_store'"):
            api.skills.list()
        self.host.skill_store = lambda: None
        with self.assertRaisesRegex(ExtensionError, "no skill library"):
            api.skills.install(folder)

    def test_install_list_replace_and_remove_on_the_hosts_library(self):
        import zipfile as _zipfile
        api = self.api_for()
        store = self.host.skill_store()
        self.assertEqual(api.skills.list(), [])
        row = api.skills.install(make_skill(self.root / "skills"))
        self.assertEqual({key: row[key] for key in ("id", "name", "goals", "languages", "version", "enabled",
                                                    "first_party", "mine")},
                         {"id": "probe-skill", "name": "Probe skill", "goals": ["documentary"], "languages": ["en"],
                          "version": "1.0", "enabled": True, "first_party": False, "mine": True})
        self.assertEqual(store.get("probe-skill").examples[0]["steps"][0]["cmd"], "marker.add")
        self.assertEqual(self.host.skill_changes, 1, "The host shows the changed library")
        owner = store.install(make_skill(self.root / "owner", "owners-skill", name="Owner's skill"))
        listed = api.skills.list()
        self.assertEqual([(item["id"], item["mine"]) for item in listed],
                         [("owners-skill", False), ("probe-skill", True)], "By name; only its own is 'mine'")
        self.assertTrue(owner.enabled)
        # A .zip of one wrapping folder installs too (the store's own unpacking and checks).
        archive = self.root / "zipped.zip"
        with _zipfile.ZipFile(archive, "w") as bundle:
            for item in make_skill(self.root / "zip-src", "zipped-skill").rglob("*"):
                if item.is_file():
                    bundle.write(item, f"zipped-skill/{item.relative_to(self.root / 'zip-src' / 'zipped-skill')}")
        self.assertEqual(api.skills.install(archive)["id"], "zipped-skill")
        # Its own skill again: replaced, the owner's off kept.
        store.set_enabled("probe-skill", False)
        again = api.skills.install(make_skill(self.root / "skills-v2", version="1.1"))
        self.assertEqual((again["version"], again["enabled"], again["mine"]), ("1.1", False, True))
        self.assertEqual(store.get("probe-skill").version, "1.1")
        api.skills.remove("probe-skill")
        self.assertNotIn("probe-skill", [skill.id for skill in store.list()])
        self.assertEqual(self.host.skill_changes, 4)
        with self.assertRaisesRegex(ExtensionError, "did not install the skill 'probe-skill'"):
            api.skills.remove("probe-skill")
        self.assertEqual(json.loads((api.data_dir / "skills.json").read_text(encoding="utf-8"))["installed"].keys(),
                         {"zipped-skill"}, "The extension's own list, in its data folder")

    def test_the_stores_checks_and_the_owners_skills_are_refusals(self):
        api = self.api_for()
        store = self.host.skill_store()
        coded = make_skill(self.root / "bad", "coded-skill")
        (coded / "helper.py").write_text("print('no')\n", encoding="utf-8")
        with self.assertRaisesRegex(ExtensionError, "program file: a skill holds no code"):
            api.skills.install(coded)
        unknown = make_skill(self.root / "bad", "unknown-step", examples=[
            {"goal": "documentary", "summary": "x", "steps": [{"cmd": "magic.do", "args": {}}]}])
        with self.assertRaisesRegex(ExtensionError, "not a registered command"):
            api.skills.install(unknown)
        granting = make_skill(self.root / "bad", "granting", permissions=["network"])
        with self.assertRaisesRegex(ExtensionError, "cannot grant permissions"):
            api.skills.install(granting)
        for bad in (self.root / "nowhere", self.root / "file.txt", 5):
            if bad == self.root / "file.txt":
                bad.write_text("x", encoding="utf-8")
            with self.assertRaises(ExtensionError, msg=repr(bad)):
                api.skills.install(bad)
        self.assertEqual(store.list(), [], "Nothing refused reached the library")
        self.assertEqual(getattr(self.host, "skill_changes", 0), 0)
        store.install(make_skill(self.root / "owner", "probe-skill", name="Owner's own"))
        with self.assertRaisesRegex(ExtensionError, "installed already .*cannot replace it"):
            api.skills.install(make_skill(self.root / "skills"))
        self.assertEqual(store.get("probe-skill").name, "Owner's own", "The owner's copy stays")
        with self.assertRaisesRegex(ExtensionError, "did not install the skill 'probe-skill'"):
            api.skills.remove("probe-skill")
        for bad in ("", None, 3):
            with self.assertRaises(ExtensionError):
                api.skills.remove(bad)
        # A skill the extension installed and the owner then edited is the owner's.
        mine = api.skills.install(make_skill(self.root / "skills", "edited-skill"))
        self.assertTrue(mine["mine"])
        text = store.get("edited-skill").folder / "SKILL.md"
        text.write_text(text.read_text(encoding="utf-8") + "\nThe owner's own line.\n", encoding="utf-8")
        self.assertFalse(next(row for row in api.skills.list() if row["id"] == "edited-skill")["mine"])
        with self.assertRaisesRegex(ExtensionError, "owner changed it since"):
            api.skills.remove("edited-skill")
        with self.assertRaisesRegex(ExtensionError, "installed already"):
            api.skills.install(make_skill(self.root / "skills-v2", "edited-skill", version="2.0"))
        self.assertIn("The owner's own line.", text.read_text(encoding="utf-8"))

    def test_the_self_test_host_has_its_own_library_in_its_run(self):
        import self_test
        test = self_test.SelfTest(self.root / "reports", data_dir=self.root / "selftest-data")
        host = self_test._ExtensionHost(test)
        manager = ExtensionManager(host.data_dir / "extensions", host)
        record = manager.install(write_v2(self.root / "pkg" / "skiller", KEEP_API, permissions=["skills"]))
        self.assertEqual(record.error, "", record.error)
        api = record.module.API
        self.assertEqual(api.skills.list(), [], "Not Cutroom's own skills: only what the extension adds")
        api.skills.install(make_skill(self.root / "skills"))
        self.assertTrue(host.skill_store().root.is_relative_to(test.folder), "Inside this run's own folder")
        self.assertEqual([row["id"] for row in api.skills.list()], ["probe-skill"])
        self.assertIn("skills changed", host.messages)
        self.assertFalse((self.root / "selftest-data" / "skills").exists(), "The data folder's library untouched")
        api.skills.remove("probe-skill")
        manager.remove("skiller")


def _template_format():
    try:
        import template_format
        return template_format
    except ImportError:
        return None


@unittest.skipUnless(_template_format(), "template_format is not written yet (another implementer, step 11)")
class ExtensionTemplatesTests(unittest.TestCase):
    """api.templates delegates to template_format and the library (docs/TEMPLATE_FORMAT_V2.md section 2)."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-ext-tpl-")
        self.root = Path(self.temporary.name)
        self.host = HostV2(self.root / "data")
        self.host.template_store = _template_format().TemplateStore(self.root / "data" / "templates")
        self.manager = ExtensionManager(self.root / "data" / "extensions", self.host)
        folder = write_v2(self.root / "pkg" / "tpl", "API = None\n\ndef activate(api):\n    global API\n    API = api\n")
        self.api = self.manager.install(folder).module.API

    def tearDown(self):
        self.temporary.cleanup()

    def test_validate_save_list_get_instantiate_delete(self):
        module = _template_format()
        examples = self.api.templates.examples()
        self.assertTrue(examples and isinstance(examples[0], dict))
        self.assertIn("cutroom-template", self.api.templates.format_spec())
        template = examples[0]
        self.assertEqual(self.api.templates.validate(template), [])
        self.assertTrue(self.api.templates.validate({"format": "nonsense"}), "Problems are listed, not raised")
        ident = self.api.templates.save(template)
        self.assertTrue(ident)
        self.assertIn(ident, [entry["id"] for entry in self.api.templates.list()])
        stored = self.api.templates.get(ident)
        self.assertEqual(stored["name"], template["name"])
        instance = self.api.templates.instantiate(ident, module.defaults(stored))
        self.assertIsInstance(instance, dict)
        self.api.templates.delete(ident)
        self.assertNotIn(ident, [entry["id"] for entry in self.api.templates.list()])
        with self.assertRaises(ExtensionError):
            self.api.templates.get(ident)
        with self.assertRaises(ExtensionError):
            self.api.templates.save({"format": "nonsense"})


class ExtensionWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_example_extension_adds_markers_as_one_undo_step_and_menu_entries(self):
        from main_window import MainWindow
        from project import Clip, Source
        with tempfile.TemporaryDirectory(prefix="cutroom-ext-ui-") as directory:
            window = MainWindow(data_dir=Path(directory) / "appdata", offer_recovery=False)
            try:
                window.editor.add_source(Source(id="s1", path=str(Path(directory) / "x.mp4"), name="x",
                                                media_type="Video", duration_ms=60000, has_video=True,
                                                has_audio=False, width=320, height=180, fps=30))
                track = next(t.id for t in window.editor.project.tracks if t.kind == "Video")
                window.editor.add_clip("s1", track, 0, 0, 12000)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                    window.extensions.install(EXAMPLE)
                window._rebuild_extensions_menu()
                titles = [a.text() for a in window.extensions_menu.actions()]
                self.assertIn("Marker Tools: Add Markers Every 5 Seconds", titles)
                before_markers = len(window.editor.project.markers)
                undo_depth = len(window.editor._undo)
                action = next(a for a in window.extensions_menu.actions() if a.text().endswith("Every 5 Seconds"))
                action.trigger()
                self.assertEqual(len(window.editor.project.markers), before_markers + 3)  # 0, 5, 10 s
                self.assertEqual(len(window.editor._undo), undo_depth + 1, "One undo step")
                window.editor.undo()
                self.assertEqual(len(window.editor.project.markers), before_markers)
                summary = next(a for a in window.extensions_menu.actions() if a.text().endswith("Summary"))
                summary.trigger()
                self.assertIn("1 clips", window.statusBar().currentMessage())
            finally:
                window.live_preview.stop()
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()


class UndecidedExtensionTests(unittest.TestCase):
    """A package copied into the extensions folder by its own installer (no state entry) stays off until the owner
    decides; the manager lists it as undecided and set_enabled records the answer either way."""

    def test_a_folder_without_a_decision_is_undecided_until_set_enabled(self):
        import shutil
        with tempfile.TemporaryDirectory(prefix="cutroom-ext-undecided-") as folder:
            root = Path(folder)
            shutil.copytree(Path(__file__).resolve().parents[1] / "extensions_examples" / "panel-demo",
                            root / "extensions" / "panel-demo")
            manager = ExtensionManager(root / "extensions", HostV2(root / "data"))
            self.assertEqual(manager.undecided, ["panel-demo"])
            self.assertFalse(manager.records["panel-demo"].enabled, "Off until the owner answers")
            manager.set_enabled("panel-demo", False)
            again = ExtensionManager(root / "extensions", HostV2(root / "data"))
            self.assertEqual(again.undecided, [], "The answer (no) is kept")
            self.assertFalse(again.records["panel-demo"].enabled)
            again.set_enabled("panel-demo", True)
            self.assertEqual(ExtensionManager(root / "extensions", HostV2(root / "data")).records["panel-demo"].enabled, True)
