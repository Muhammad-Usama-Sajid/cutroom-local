"""The hub logic with a stand-in ``api`` object (no window, no network, no real model): the licence guard, the
credits, the capabilities from canned model lists, the content filter through a scripted ``check_media``, the
placeholder card, search (library first, then the keyed sources, cached), thumbnails, fetch / generate / finish
through the command layer stand-in on a real editor, each command's example on the fixture with an exact undo,
the free-tier notice, browser imports, the templates, and the install check.

The stand-in follows docs/ASSET_HUB.md section 1 and docs/EXTENSION_API_V2.md: ``asset_library`` (the core
AssetLibrary on a temporary folder, with the contract's ``add`` / ``get`` / ``path(id)`` and the video and audio
kinds), ``check_media`` (scripted by file name), ``secrets``, ``settings``, ``templates`` (the core TemplateStore in
a temporary folder), ``providers``, ``render.frame`` (a solid frame), ``run_command`` (dispatches to the registered
handlers on the stand-in's editor), ``register_command`` / ``register_fixture``, ``playhead_ms``, ``brand_kit``,
``project_snapshot``, ``run_job`` (runs the work at once). The core (project, command_fixtures, asset_library,
template_format) is imported from the repository root: the tests run from the checkout.
"""

from __future__ import annotations

import base64
from copy import deepcopy
from datetime import datetime
import importlib.util
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from uuid import uuid4

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import asset_library  # noqa: E402
import command_fixtures  # noqa: E402
from project import Editor  # noqa: E402
import template_format  # noqa: E402


def load_module(name: str):
    full = f"cutroom_extension_asset_hub.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


hub_module = load_module("hub")
sources = load_module("sources")
HubError = hub_module.HubError
LICENCES = hub_module.LICENCES
KIT = {"name": "Channel kit",
       "colors": {"primary": "#1f6feb", "accent": "#ffd400", "background": "#101418", "text": "#ffffff",
                  "caption_highlight": "#ffd400"},
       "fonts": {"heading": {"family": "Segoe UI"}, "body": {"family": "Segoe UI"}, "caption": {"family": "Segoe UI"}},
       "logos": {"primary": None, "light": None, "dark": None, "icon": None}}


# ----------------------------------------------------------------------------- pictures for the tests
def png_bytes(color: str, width: int = 64, height: int = 36) -> bytes:
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage
    hub_module._ensure_gui()
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def circle_mask(width: int, height: int):
    """A grayscale mask: a white disc on black (a 'person' in the middle)."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    mask = QImage(width, height, QImage.Format.Format_Grayscale8)
    mask.fill(QColor("#000000"))
    painter = QPainter(mask)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#ffffff"))
    painter.drawEllipse(QPointF(width / 2, height / 2), width / 4, height / 4)
    painter.end()
    return mask


def pixel(path, x: int, y: int) -> tuple:
    from PySide6.QtGui import QImage
    image = QImage(str(path))
    colour = image.pixelColor(x, y)
    return colour.red(), colour.green(), colour.blue(), colour.alpha()


# ----------------------------------------------------------------------------- the stand-in api
class FakeLibrary(asset_library.AssetLibrary):
    """The core library with the contract's additions: add(path, kind, name, tags, provenance) with the full
    provenance (credit, licence_url, source_id, use), the video and audio kinds, get(id), path(id)."""

    KINDS = {**asset_library.KINDS, "video": (".mp4", ".mov", ".webm", ".mkv"),
             "audio": (".mp3", ".wav", ".ogg", ".flac", ".m4a")}
    PROVENANCE = ("source", "author", "license", "url", "credit", "licence_url", "source_id", "use")

    def add(self, path, kind, name="", tags=(), provenance=None):
        source = Path(path)
        if kind not in self.KINDS or source.suffix.lower() not in self.KINDS[kind]:
            raise ValueError(f"Choose a {' / '.join(self.KINDS.get(kind, ()))} file for a {kind} asset.")
        if not source.is_file():
            raise ValueError("The file is missing.")
        ident = uuid4().hex
        folder = self.root / f"{kind}s"
        folder.mkdir(exist_ok=True)
        target = folder / f"{ident}{source.suffix.lower()}"
        shutil.copyfile(source, target)
        record = {"id": ident, "kind": kind, "name": (name or source.stem)[:120], "file": f"{kind}s/{target.name}",
                  "original_name": source.name, "tags": [str(t)[:40] for t in tags][:20],
                  "provenance": {key: str((provenance or {}).get(key, ""))[:500] for key in self.PROVENANCE},
                  "added": datetime.now().isoformat(timespec="seconds")}
        data = self._read()
        data["assets"].append(record)
        self._write(data)
        return record

    def get(self, ident):
        record = next((a for a in self.assets() if a["id"] == ident), None)
        if record is None:
            raise ValueError("That asset is no longer in the library.")
        return deepcopy(record)

    def path(self, asset):
        if isinstance(asset, str):
            asset = self.get(asset)
        return super().path(asset)


class FakeSecrets:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name, "")

    def set(self, name, value):
        self.values[name] = value


class FakeSettings(dict):
    def set(self, key, value):
        self[key] = value


class FakeTemplates:
    """api.templates on the core TemplateStore in a temporary folder."""

    def __init__(self, folder: Path):
        self.store = template_format.TemplateStore(folder)
        self.saved = []

    def list(self):
        return self.store.list()

    def get(self, ident):
        return self.store.get(ident)

    def save(self, template, assets=None, fonts=None, preview=None):
        ident = self.store.save(template, assets=assets, fonts=fonts, preview=preview)
        self.saved.append(ident)
        return ident

    def delete(self, ident):
        self.store.delete(ident)

    def validate(self, template):
        return template_format.problems(template)


class ScriptedProvider:
    id = "scripted"

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete_json(self, system, prompt, schema):
        self.requests.append((system, prompt, schema))
        return deepcopy(self.answers.pop(0))


class FakeProviders:
    def __init__(self, scripted=None, chosen="ollama"):
        self.scripted = scripted
        self.chosen = chosen

    def list(self):
        return [{"id": "ollama", "title": "Ollama", "leaves_pc": False, "configured": True},
                {"id": "gemini", "title": "Gemini", "leaves_pc": True, "configured": True}]

    def choice(self, task="plan"):
        return {"provider": self.chosen, "model": "", "endpoint": ""}

    def choose(self, task, provider_id, model="", endpoint=""):
        self.chosen = provider_id

    def make(self, task="plan"):
        if self.scripted is None:
            raise ValueError("No model is configured.")
        return self.scripted

    def spend(self, provider_id, model, *, unit, amount=1.0, task="generate"):
        """As api.providers.spend: consent and the video's budget before paid work (refused: an error, nothing
        sent); done() counts it."""
        self.spends = getattr(self, "spends", []) + [(provider_id, unit, amount, task)]
        refusal = getattr(self, "refuse_spend", "")
        if refusal:
            raise ValueError(refusal)
        return lambda: setattr(self, "counted", getattr(self, "counted", 0) + 1)


class FakeRender:
    """Frames are solid red: the mean colour a match_color step tints toward."""

    def __init__(self, color="#ff0000"):
        self.color = color
        self.calls = []

    def frame(self, project_dict, at_ms, out_png, height=270):
        self.calls.append((at_ms, Path(out_png)))
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        Path(out_png).write_bytes(png_bytes(self.color))
        return Path(out_png)


class FakeAPI:
    api_version = 2
    app_version = "0.5.0"

    def __init__(self, root: Path, *, kit=KIT, scripted=None):
        self.data_dir = root / "extensions-data" / "asset-hub"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.asset_library = FakeLibrary(root / "appdata")
        self.templates = FakeTemplates(root / "appdata" / "templates")
        self.secrets = FakeSecrets()
        self.settings = FakeSettings()
        self.providers = FakeProviders(scripted)
        self.render = FakeRender()
        self.kit = kit
        self.playhead_ms = 2000
        self.verdicts: dict[str, str] = {}      # a file name part -> "held" / "blocked"
        self.checked: list[str] = []
        self.registered: dict[str, dict] = {}
        self.fixtures: dict[str, object] = {}
        self.commands: list[tuple[str, dict]] = []
        self.imported: list[list] = []
        self.menu: list[str] = []
        self.panels: list[tuple[str, str]] = []
        self.status: list[str] = []
        self.jobs: list[str] = []
        self.log = logging.getLogger("test.asset-hub")
        self.editor, self.refs = command_fixtures.basic()

    # -- v2.1 additions ---------------------------------------------------------------
    def register_command(self, spec):
        self.registered[spec["id"]] = spec

    def register_fixture(self, name, factory):
        self.fixtures[name] = factory

    def check_media(self, path):
        self.checked.append(str(path))
        name = Path(path).name
        for part, status in self.verdicts.items():
            if part in name:
                return {"status": status, "score": 0.9 if status == "blocked" else 0.7}
        return {"status": "ok", "score": 0.01}

    # -- v2 ---------------------------------------------------------------------------
    def run_command(self, command_id, args):
        self.commands.append((command_id, deepcopy(args)))
        spec = self.registered.get(command_id)
        if spec is None:
            raise ValueError(f"Unknown command {command_id}.")
        return spec["handler"](self.editor, **args)

    def project_snapshot(self):
        return deepcopy(self.editor.project)

    def brand_kit(self):
        return deepcopy(self.kit)

    def import_media(self, paths):
        self.imported.append(list(paths))
        return []

    def run_job(self, work, done, failed=None, label=""):
        self.jobs.append(label)

        class Cancel:
            def is_set(self):
                return False
        try:
            result = work(Cancel(), lambda text: None)
        except Exception as error:  # noqa: BLE001 - the app reports a failed job through failed(message)
            if failed is None:
                raise
            failed(str(error))
            return
        done(result)

    def add_panel(self, key, title, factory):
        self.panels.append((key, title))

    def show_panel(self, key):
        pass

    def add_command(self, title, callback, shortcut=None):
        self.menu.append(title)

    def show_status(self, text):
        self.status.append(text)

    def selected_clip_ids(self):
        return []


PNG_BLUE = png_bytes("#2358a8", 320, 180)
TODAY = "2026-11-13"  # The date the model table is read on, so the stop dates in it do not move the tests.
GEMINI_NONE = {"models": []}
GEMINI_TEXT = {"models": [{"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash",
                           "supportedGenerationMethods": ["generateContent", "countTokens"]}]}
GEMINI_IMAGE = {"models": [
    {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/gemini-2.5-flash-image", "supportedGenerationMethods": ["generateContent"]},
    {"name": "models/imagen-4.0-generate-001", "supportedGenerationMethods": ["predict"]},
    {"name": "models/veo-3.0-generate-001", "supportedGenerationMethods": ["predictLongRunning"]}]}
PEXELS = {"photos": [{"id": 77, "width": 320, "height": 180, "url": "https://www.pexels.com/photo/77/",
                      "photographer": "Ann Example", "alt": "Blue sky",
                      "src": {"original": "https://images.pexels.com/photos/77/pexels-photo-77.png",
                              "large2x": "https://images.pexels.com/photos/77/pexels-photo-77.png?w=1880",
                              "medium": "https://images.pexels.com/photos/77/pexels-photo-77.png?h=350"}}]}
FREESOUND_NC = {"results": [{"id": 9, "name": "Thunder", "license": "http://creativecommons.org/licenses/by-nc/4.0/",
                             "username": "stormchaser", "duration": 2.0, "url": "https://freesound.org/s/9/",
                             "previews": {"preview-hq-mp3": "https://cdn.freesound.org/previews/9/9-hq.mp3"},
                             "images": {"waveform_m": "https://cdn.freesound.org/displays/9/9_wave_M.png"}}]}
OPENVERSE_ND = {"results": [
    {"id": "nd-1", "title": "Lighthouse", "creator": "someone", "license": "by-nd", "license_version": "4.0",
     "license_url": "https://creativecommons.org/licenses/by-nd/4.0/",
     "url": "https://upload.example.org/lighthouse.png", "foreign_landing_url": "https://x/l",
     "thumbnail": "https://api.openverse.org/v1/images/nd-1/thumb/", "width": 320, "height": 180,
     "filetype": "png"}]}


def fake_transport(answers=None, files=None):
    return sources.FakeTransport(answers or {}, files or {})


class HubTestCase(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="asset-hub-")
        self.root = Path(self.temporary.name)
        self.api = FakeAPI(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def hub(self, answers=None, files=None, **options) -> "hub_module.Hub":
        hub = hub_module.Hub(self.api, transport=fake_transport(answers, files))
        hub.fixture_library_factory = FakeLibrary
        for key, value in options.items():
            setattr(hub, key, value)
        return hub

    def add_sample(self, library=None, kind="image"):
        library = library or self.api.asset_library
        name = "sample-icon.svg" if kind == "icon" else "sample-photo.png"
        return library.add(PACKAGE_DIR / "samples" / name, kind, name=f"Sample {kind}", tags=["sample"],
                           provenance=dict(hub_module.SAMPLE_PROVENANCE))


# ----------------------------------------------------------------------------- the tests
class GuardTests(HubTestCase):
    def test_licence_guard_table_for_video_commercial_and_redistribute(self):
        for name, terms in LICENCES.items():
            record = {"licence": name, "title": "Thing"}
            ok, note = hub_module.allowed(record, "video")
            self.assertTrue(ok, f"{name}: every known licence allows use inside a video")
            ok, reason = hub_module.allowed(record, "commercial")
            self.assertEqual(ok, terms["commercial"], name)
            if not ok:
                self.assertIn("noncommercial", reason)
            ok, reason = hub_module.allowed(record, "redistribute")
            self.assertFalse(ok, f"{name}: never as a standalone file")
            self.assertIn("standalone file", reason)
            if terms["no_derivatives"]:
                self.assertIn("unchanged only", note)
            if terms["share_alike"]:
                self.assertIn("share-alike", note)
        ok, reason = hub_module.allowed({"licence": "Mystery licence", "title": "Odd"}, "video")
        self.assertFalse(ok)
        self.assertIn("does not know", reason)
        library_record = {"name": "Sound", "provenance": {"license": "CC BY-NC", "use": "noncommercial"}}
        ok, note = hub_module.allowed(library_record, "video")
        self.assertTrue(ok)
        self.assertIn("noncommercial use only", note)
        self.assertEqual(hub_module.licence_terms(library_record)[2], "noncommercial")
        with self.assertRaises(HubError):
            hub_module.allowed(library_record, "print")

    def test_prompt_problem_names_the_word(self):
        self.assertEqual(hub_module.prompt_problem("a calm blue card"), "")
        self.assertIn("naked", hub_module.prompt_problem("a naked statue"))
        self.assertIn("content policy", hub_module.prompt_problem("NSFW art"))
        self.assertEqual(hub_module.prompt_problem("sussex downs"), "", "whole words only")

    def test_capabilities_none_text_image_and_403(self):
        for answer, expected in ((GEMINI_NONE, (False, False, False)), (GEMINI_TEXT, (True, False, False)),
                                 (GEMINI_IMAGE, (True, True, True))):
            caps = hub_module.capabilities(fake_transport({"/v1beta/models": answer}), "KEY", TODAY)
            self.assertEqual((caps["text"], caps["image"], caps["video"]), expected)
        caps = hub_module.capabilities(fake_transport({"/v1beta/models": GEMINI_IMAGE}), "KEY", TODAY)
        self.assertEqual(caps["image_model"], "gemini-2.5-flash-image")
        # Imagen 4 stopped working on 17 August 2026 (model_catalog): never chosen (it was the first Imagen listed).
        self.assertEqual(caps["imagen_model"], "")
        self.assertIn("imagen-4.0-generate-001 (stopped working on 17 August 2026)", caps["retired"])
        self.assertEqual(caps["text_model"], "gemini-2.5-flash")
        text_only = hub_module.capabilities(fake_transport({"/v1beta/models": GEMINI_TEXT}), "KEY")
        self.assertIn("placeholder", text_only["reason"])

        class Forbidden:
            def get_json(self, url, headers=None, params=None):
                raise HubError("generativelanguage.googleapis.com refused the key (403): check the key under Keys....")
        caps = hub_module.capabilities(Forbidden(), "BAD")
        self.assertEqual((caps["text"], caps["image"], caps["video"]), (False, False, False))
        self.assertIn("403", caps["reason"])
        caps = hub_module.capabilities(fake_transport(), "")
        self.assertFalse(caps["text"])
        self.assertIn("No Gemini key", caps["reason"])
        hub = self.hub({"/v1beta/models": GEMINI_IMAGE}, today=TODAY)
        self.assertFalse(hub.capabilities()["image"], "no key stored: none, without a request")
        self.assertEqual(hub.transport.calls, [])
        hub.set_key("gemini", "KEY")
        self.assertTrue(hub.capabilities()["image"])
        hub.capabilities()
        self.assertEqual(len(hub.transport.calls), 1, "asked once per session")

    def test_the_newest_working_image_model_not_the_first_listed(self):
        listed = {"models": [
            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-2.5-flash-image", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-nano-banana-2.1", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/veo-3.1-generate-preview", "supportedGenerationMethods": ["predictLongRunning"]}]}
        caps = hub_module.capabilities(fake_transport({"/v1beta/models": listed}), "KEY", TODAY)
        self.assertEqual(caps["image_model"], "gemini-nano-banana-2.1", "not the first image model the key lists")
        self.assertEqual(caps["video_model"], "", "the Veo 3.1 preview ids stopped on 22 October 2026")
        self.assertFalse(caps["video"])
        later = hub_module.capabilities(fake_transport({"/v1beta/models": listed}), "KEY", "2027-04-01")
        self.assertEqual(later["image_model"], "gemini-nano-banana-2.1")

    def test_only_retired_image_models_give_placeholder_cards_and_say_why(self):
        listed = {"models": [
            {"name": "models/gemini-2.5-flash", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/imagen-4.0-generate-001", "supportedGenerationMethods": ["predict"]},
            {"name": "models/imagen-4.0-ultra-generate-001", "supportedGenerationMethods": ["predict"]}]}
        caps = hub_module.capabilities(fake_transport({"/v1beta/models": listed}), "KEY", TODAY)
        self.assertFalse(caps["image"])
        self.assertEqual((caps["image_model"], caps["imagen_model"]), ("", ""))
        self.assertIn("stopped working on 17 August 2026", caps["reason"])
        self.assertIn("placeholder cards", caps["reason"])

    def test_a_retired_saved_model_is_replaced_with_a_status_line(self):
        saved = {"provider": "gemini", "model": "gemini-2.5-flash-preview-tts", "endpoint": ""}
        chosen = []
        self.api.providers.choice = lambda task="plan": dict(saved)
        self.api.providers.choose = lambda task, provider, model="", endpoint="": chosen.append((task, provider,
                                                                                                model))
        hub = self.hub({"/v1beta/models": GEMINI_TEXT}, today="2026-11-20")
        hub.capabilities()
        self.assertEqual(chosen, [(hub_module.TASK, "gemini", "gemini-3.8-flash-tts")])
        self.assertEqual(len(self.api.status), 1)
        self.assertIn("stopped working on 17 November 2026", self.api.status[0])
        hub.capabilities()
        self.assertEqual(len(self.api.status), 1, "checked once per session")
        working = self.hub({"/v1beta/models": GEMINI_TEXT}, today="2026-11-13")  # Before the stop: unchanged.
        self.assertEqual(working.check_saved_model(), "")
        self.assertEqual(len(chosen), 1)

    def test_the_card_leaves_the_process_font_list_as_it_was(self):
        """The fonts the card loads for the offscreen platform go again after the drawing: kept, they changed how
        every later caption in the same process was drawn (found by the editor's full test suite)."""
        from PySide6.QtGui import QFontDatabase
        before = sorted(QFontDatabase.families())
        hub_module.placeholder_card("words on a card", "#2358a8", (320, 180), self.root / "fonts.png")
        self.assertEqual(sorted(QFontDatabase.families()), before)

    def test_placeholder_card_draws_a_readable_png_of_the_asked_size(self):
        out = self.root / "card.png"
        path = hub_module.placeholder_card("a calm blue card with soft light", "#2358a8", (640, 360), out)
        self.assertEqual(path, out)
        self.assertEqual(hub_module.image_size(path), (640, 360))
        from PySide6.QtGui import QImage
        image = QImage(str(path))
        light = sum(1 for y in range(0, 360, 3) for x in range(0, 640, 3)
                    if image.pixelColor(x, y).red() > 200 and image.pixelColor(x, y).green() > 200)
        background = sum(1 for y in range(0, 360, 3) for x in range(0, 640, 3)
                         if image.pixelColor(x, y).name() == "#2358a8")
        self.assertGreater(light, 150, "the words are drawn in a light colour")
        self.assertGreater(background, 15000, "most of the card is the colour")
        with self.assertRaises(HubError):
            hub_module.placeholder_card("x", "#2358a8", (8, 8), self.root / "tiny.png")
        wide = hub_module.placeholder_card("x", "#ffffff", (320, 180), self.root / "white.png")
        self.assertEqual(hub_module.image_size(wide), (320, 180))

    def test_credits_for_a_project_with_two_library_sources(self):
        library = self.api.asset_library
        (self.root / "cc.png").write_bytes(PNG_BLUE)
        (self.root / "px.png").write_bytes(PNG_BLUE)
        credit = "\"Lighthouse\" by someone is licensed under CC BY (https://creativecommons.org/licenses/by/4.0/)"
        credited = library.add(self.root / "cc.png", "image", name="Lighthouse", provenance={
            "source": "Openverse", "author": "someone", "license": "CC BY", "url": "https://x/l", "credit": credit,
            "licence_url": "https://creativecommons.org/licenses/by/4.0/", "use": "commercial"})
        optional = library.add(self.root / "px.png", "image", name="Blue sky", provenance={
            "source": "Pexels", "author": "Ann Example", "license": "Pexels License",
            "url": "https://www.pexels.com/photo/77/", "credit": "", "use": "commercial"})
        from project import Source
        editor = self.api.editor
        for record in (credited, optional):
            editor.add_source(Source(record["id"][:8], str(library.path(record["id"])), record["name"], "Image", 5000,
                                     True, False, 320, 180))
        lines = hub_module.credits(editor.project, library)
        self.assertEqual(lines, [credited["provenance"]["credit"]])
        both = hub_module.credits(editor.project.to_dict(), library, always=True)
        self.assertEqual(len(both), 2)
        self.assertEqual(both[1], "Blue sky by Ann Example (Pexels, Pexels License) https://www.pexels.com/photo/77/")
        hub = self.hub()
        self.assertEqual(hub.credits(fmt="text"), lines[0])
        self.api.settings["credits_always"] = True
        self.assertEqual(hub.credits(fmt="markdown").splitlines(), [f"- {line}" for line in both])
        with self.assertRaises(HubError):
            hub.credits(fmt="html")


class SearchTests(HubTestCase):
    def test_search_lists_the_library_first_then_keyed_sources_and_caches(self):
        photo = self.add_sample()
        hub = self.hub({"api.pexels.com/v1/search": PEXELS})
        self.assertEqual([s["id"] for s in hub.sources()][:3], ["library", "pexels", "unsplash"])
        self.assertEqual(hub.available_sources(), ["openverse", "wikimedia", "iconify", "polyhaven"],
                         "without keys: the sources that need none (Flaticon has no API)")
        results = hub.search("sample", kinds=["photo"], sources=["library"], limit=5)
        self.assertEqual([r["source"] for r in results], ["library"])
        self.assertEqual(results[0]["id"], photo["id"])
        self.assertEqual(results[0]["kind"], "photo")
        self.assertEqual(results[0]["licence"], "CC0")
        self.assertTrue(Path(results[0]["thumbnail"]).is_file(), "a library picture is its own thumbnail")
        hub.set_key("pexels", "KEY")
        listing = {s["id"]: s for s in hub.sources()}
        self.assertTrue(listing["pexels"]["has_key"])
        self.assertFalse(listing["unsplash"]["has_key"])
        self.assertIn("unsplash.com/developers", listing["unsplash"]["key_help"])
        self.assertEqual(hub.available_sources()[0], "pexels")
        results = hub.search("sample", kinds=["photo"], limit=5)
        self.assertEqual([r["source"] for r in results], ["library", "pexels"],
                         "the default search: the library, then the keyed and keyless sources; the two keyless "
                         "photo sources have no canned answer and are skipped with a note, never an error")
        self.assertEqual(len(hub.notes), 2, hub.notes)
        self.assertTrue(all("No canned answer" in note for note in hub.notes))
        self.assertEqual(tuple(results[1]), sources.RESULT_KEYS, "exactly the contract's keys")
        self.assertEqual(results[1]["title"], "Blue sky")
        calls = len(hub.transport.calls)
        hub.search("sample", kinds=["photo"], sources=["library", "pexels"], limit=5)
        self.assertEqual(len(hub.transport.calls), calls, "the same query is answered from the session cache")
        explicit = hub.search("sample", kinds=["photo"], sources=["pexels"], limit=5)
        self.assertEqual([r["source"] for r in explicit], ["pexels"])
        with self.assertRaises(HubError):
            hub.search("sample", kinds=["photo"], sources=["unsplash"], limit=5)
        with self.assertRaises(HubError):
            hub.search("sample", kinds=["photo"], sources=["openverse"], limit=5)
        with self.assertRaises(HubError):
            hub.search("   ")
        with self.assertRaises(HubError):
            hub.search("x", kinds=["poster"])
        self.assertEqual(hub.search("sample", kinds=["icon"], sources=["pexels"]), [],
                         "a source without the kind is skipped")

    def test_set_key_refuses_what_takes_no_key(self):
        hub = self.hub()
        with self.assertRaises(HubError):
            hub.set_key("openverse", "x")
        with self.assertRaises(HubError):
            hub.set_key("pexels", "two words")
        hub.set_key("freesound", "TOK")
        self.assertEqual(self.api.secrets.values, {"freesound": "TOK"})

    def test_thumbnails_are_classified_and_held_or_blocked_ones_are_discarded(self):
        hub = self.hub(files={"thumbs/ok.png": PNG_BLUE, "thumbs/held.png": PNG_BLUE, "thumbs/blocked.png": PNG_BLUE})
        self.api.verdicts = {"held": "held", "blocked": "blocked"}
        folder = self.root / "thumbnails"

        def result(ident):
            return {"source": "openverse", "id": ident, "thumbnail": f"https://x/thumbs/{ident}.png"}
        path = hub.thumbnail(result("ok"), folder)
        self.assertTrue(path.is_file())
        self.assertEqual(path, folder / "openverse" / "ok.png")
        for ident in ("held", "blocked"):
            with self.assertRaises(HubError) as caught:
                hub.thumbnail(result(ident), folder)
            self.assertIn(ident, str(caught.exception))
            self.assertFalse((folder / "openverse" / f"{ident}.png").exists(), "a refused picture is deleted")
            with self.assertRaises(HubError):
                hub.thumbnail(result(ident), folder)
        self.assertEqual(len(self.api.checked), 3, "each thumbnail is checked once")
        with self.assertRaises(OSError):
            hub.thumbnail(result("missing"), folder)
        with self.assertRaises(OSError):
            hub.thumbnail({"source": "x", "id": "1", "thumbnail": ""}, folder)


class FetchTests(HubTestCase):
    def test_fetch_downloads_checks_adds_to_the_library_and_places_at_the_playhead_in_one_undo_step(self):
        hub = self.hub({"api.pexels.com/v1/search": PEXELS},
                       files={"pexels-photo-77.png?w=1880": PNG_BLUE})
        hub.register()
        self.assertEqual(sorted(self.api.registered), ["asset.credits", "asset.fetch", "asset.finish",
                                                       "asset.generate", "asset.search"])
        hub.set_key("pexels", "KEY")
        results = hub.search("sky", kinds=["photo"], sources=["pexels"])
        editor = self.api.editor
        before = editor.project.to_dict()
        outcome = hub.fetch(results[0], to="timeline")
        self.assertEqual(self.api.commands[-1][0], "asset.fetch")
        record = self.api.asset_library.get(outcome["library_id"])
        self.assertEqual(record["kind"], "image")
        self.assertEqual(record["provenance"], {
            "source": "Pexels", "author": "Ann Example", "license": "Pexels License",
            "url": "https://www.pexels.com/photo/77/", "credit": "", "licence_url": "https://www.pexels.com/license/",
            "source_id": "77", "use": "commercial"})
        self.assertTrue(any("pexels" in checked and "77.png" in checked for checked in self.api.checked))
        source = editor.project.source(outcome["source_id"])
        self.assertEqual(source.media_type, "Image")
        self.assertEqual((source.width, source.height), (320, 180))
        self.assertEqual(Path(source.path), self.api.asset_library.path(record["id"]).resolve())
        clip = editor.project.clip(outcome["clip_id"])
        self.assertEqual(clip.start_ms, 2000, "at the playhead")
        track = editor.project.track(clip.track_id)
        self.assertEqual(track.kind, "Video")
        self.assertNotIn(track.id, ("v1", "v2"), "V1 and V2 are busy at 2 s: a new track")
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before, "one undo step restores the project exactly")
        editor.redo()
        self.assertIsNotNone(editor.project.clip(outcome["clip_id"]))
        again = hub.fetch(results[0], to="bin")
        self.assertEqual(again["source_id"], outcome["source_id"], "the same file is one Media Bin item")
        self.assertEqual(again["clip_id"], "")

    def test_fetch_refuses_a_held_download_and_deletes_it(self):
        hub = self.hub({"api.pexels.com/v1/search": PEXELS}, files={"pexels-photo-77.png?w=1880": PNG_BLUE})
        hub.register()
        hub.set_key("pexels", "KEY")
        self.api.verdicts = {"77": "held"}
        results = hub.search("sky", kinds=["photo"], sources=["pexels"])
        with self.assertRaises(HubError) as caught:
            hub.fetch(results[0], to="bin")
        self.assertIn("held for review", str(caught.exception))
        self.assertEqual(list((self.api.data_dir / "downloads" / "pexels").iterdir()), [])
        self.assertEqual(self.api.asset_library.assets(), [])

    def test_fetch_needs_a_result_of_this_session_and_records_noncommercial_use(self):
        hub = self.hub({"freesound.org/apiv2/search/text/": FREESOUND_NC}, files={"9-hq.mp3": b"ID3fake"})
        hub.register()
        with self.assertRaises(HubError) as caught:
            hub.cmd_fetch(self.api.editor, "pexels", id="123")
        self.assertIn("Search first", str(caught.exception))
        hub.set_key("freesound", "TOK")
        sound = hub.search("thunder", kinds=["audio"], sources=["freesound"])[0]
        self.assertEqual(sound["use"], "noncommercial")
        outcome = hub.fetch(sound, to="bin")
        record = self.api.asset_library.get(outcome["library_id"])
        self.assertEqual(record["kind"], "audio")
        self.assertEqual(record["provenance"]["use"], "noncommercial")
        self.assertIn("CC BY-NC", record["provenance"]["credit"])
        self.assertIn("noncommercial", outcome["notes"])
        source = self.api.editor.project.source(outcome["source_id"])
        self.assertEqual((source.media_type, source.duration_ms), ("Audio", 2000),
                         "an unprobeable file is described from the result's metadata")
        unknown = {"source": "openverse", "id": "u1", "kind": "photo", "title": "Odd", "licence": "Weird",
                   "use": "unknown", "download": "https://x/u1.png", "ext": ".png"}
        hub._remember(unknown)
        with self.assertRaises(HubError) as caught:
            hub.fetch(unknown)
        self.assertIn("does not know", str(caught.exception))
        with self.assertRaises(HubError):
            hub.cmd_fetch(self.api.editor, "library", id="nope")

    def test_browser_import_records_the_flaticon_credit(self):
        hub = self.hub()
        download = self.root / "arrow-down.svg"
        download.write_text((PACKAGE_DIR / "samples" / "sample-icon.svg").read_text(encoding="utf-8"),
                            encoding="utf-8")
        record = hub.browser_import(download, source="Flaticon", author="Freepik", licence="",
                                    url="https://www.flaticon.com/free-icon/1")
        self.assertEqual(record["credit"], "Icon by Freepik on Flaticon")
        self.assertEqual(record["kind"], "icon")
        self.assertEqual(record["provenance"]["license"], "Flaticon Free License")
        self.assertEqual(record["provenance"]["source"], "Flaticon")
        self.assertIn(record["id"], [a["id"] for a in self.api.asset_library.assets()])
        self.assertTrue(download.is_file(), "the owner's download is copied, never moved")
        (self.root / "photo.png").write_bytes(PNG_BLUE)
        plain = hub.browser_import(self.root / "photo.png", source="a blog", author="Kim", licence="CC BY-SA 4.0")
        self.assertEqual(plain["provenance"]["license"], "CC BY-SA")
        self.assertIn("Kim", plain["credit"])
        with self.assertRaises(HubError):
            hub.browser_import(self.root / "photo.png", source="x", licence="all rights reserved")
        with self.assertRaises(HubError):
            hub.browser_import(self.root / "missing.png", source="x")


class GenerateTests(HubTestCase):
    def test_generate_makes_a_placeholder_without_image_access_and_a_picture_with_it(self):
        picture = png_bytes("#00ff00", 320, 180)
        hub = self.hub({"/v1beta/models": GEMINI_TEXT})
        hub.register()
        outcome = hub.generate("a calm blue card", size="16:9", to="bin")
        self.assertTrue(outcome["placeholder"])
        self.assertIn("No Gemini key", outcome["reason"])
        record = self.api.asset_library.get(outcome["library_id"])
        self.assertEqual(record["provenance"]["license"], "Placeholder")
        self.assertIn("placeholder", record["tags"])
        self.assertEqual(hub_module.image_size(self.api.asset_library.path(record["id"])), (1280, 720))
        self.assertEqual(pixel(outcome["path"], 2, 2)[:3], (0x1f, 0x6f, 0xeb), "the Brand Kit's primary colour")
        self.assertEqual(self.api.editor.project.source(outcome["source_id"]).media_type, "Image")
        with self.assertRaises(HubError) as caught:
            hub.generate("a naked statue")
        self.assertIn("content policy", str(caught.exception))
        with self.assertRaises(HubError):
            hub.generate("   ")
        hub.set_key("gemini", "KEY")
        self.assertFalse(hub.capabilities()["image"])
        outcome = hub.cmd_generate(self.api.editor, "a calm blue card", size="9:16")
        self.assertTrue(outcome["placeholder"])
        self.assertIn("no image model", outcome["reason"])
        self.assertEqual(hub_module.image_size(outcome["path"]), (720, 1280))

        encoded = base64.b64encode(picture).decode("ascii")
        hub = self.hub({"/v1beta/models": GEMINI_IMAGE,
                        ":generateContent": {"candidates": [{"content": {"parts": [
                            {"text": "Here is the picture."},
                            {"inlineData": {"mimeType": "image/png", "data": encoded}}]},
                            "finishReason": "STOP"}]}})
        hub.register()
        hub.set_key("gemini", "KEY")
        outcome = hub.generate("a green field", size="16:9", to="timeline")
        self.assertFalse(outcome["placeholder"])
        self.assertEqual(outcome["reason"], "")
        self.assertEqual(Path(outcome["path"]).read_bytes(), picture)
        self.assertTrue(any("green-field" in checked for checked in self.api.checked), "checked before it is saved")
        record = self.api.asset_library.get(outcome["library_id"])
        self.assertEqual(record["provenance"]["license"], "Generated")
        self.assertIn("gemini-2.5-flash-image", record["provenance"]["source"])
        method, url, headers, body = hub.transport.calls[-1]
        self.assertEqual(method, "POST")
        self.assertIn("gemini-2.5-flash-image:generateContent", url)
        self.assertEqual(headers["x-goog-api-key"], "KEY")
        self.assertEqual(body["generationConfig"]["responseModalities"], ["IMAGE"])
        self.assertEqual(body["generationConfig"]["imageConfig"]["aspectRatio"], "16:9")
        self.assertEqual(self.api.editor.project.clip(outcome["clip_id"]).start_ms, 2000)
        self.assertEqual(self.api.providers.spends, [("gemini", "image", 1, "asset-hub")])
        self.assertEqual(self.api.providers.counted, 1, "the picture's price was counted once")

    def test_a_paid_picture_waits_for_consent_and_the_videos_budget(self):
        """Architecture audit (17 Nov 2026): asset.generate went to Gemini with no consent and no budget. Refused
        by api.providers.spend (declined, a Local video, over the budget): nothing is sent, a placeholder is made."""
        hub = self.hub({"/v1beta/models": GEMINI_IMAGE, ":generateContent": {"candidates": []}})
        hub.register()
        hub.set_key("gemini", "KEY")
        self.api.providers.refuse_spend = "Paused at this video's budget. Nothing was sent."
        outcome = hub.generate("a green field")
        self.assertTrue(outcome["placeholder"])
        self.assertIn("Nothing was sent", outcome["reason"])
        self.assertFalse(any(":generateContent" in call[1] for call in hub.transport.calls), "no paid request")
        self.assertEqual(getattr(self.api.providers, "counted", 0), 0)

    def test_a_generated_picture_the_policy_holds_is_refused_and_a_refusal_falls_back_to_a_card(self):
        picture = png_bytes("#00ff00", 320, 180)
        encoded = base64.b64encode(picture).decode("ascii")
        hub = self.hub({"/v1beta/models": GEMINI_IMAGE,
                        ":generateContent": {"candidates": [{"content": {"parts": [
                            {"inlineData": {"mimeType": "image/png", "data": encoded}}]}}]}})
        hub.register()
        hub.set_key("gemini", "KEY")
        self.api.verdicts = {"green": "blocked"}
        with self.assertRaises(HubError) as caught:
            hub.generate("a green field")
        self.assertIn("blocked", str(caught.exception))
        self.assertEqual(self.api.asset_library.assets(), [])
        self.assertEqual([p.name for p in (self.api.data_dir / "generated").iterdir()], [], "deleted")
        refused = self.hub({"/v1beta/models": GEMINI_IMAGE,
                            ":generateContent": {"promptFeedback": {"blockReason": "SAFETY"}, "candidates": []}})
        refused.register()
        refused.set_key("gemini", "KEY")
        outcome = refused.generate("a quiet lake")
        self.assertTrue(outcome["placeholder"])
        self.assertIn("SAFETY", outcome["reason"])
        self.assertIn("placeholder card was made instead", outcome["reason"])


class FinishTests(HubTestCase):
    def fixture(self, hub):
        editor, refs = hub.fixture()
        return editor, refs

    def test_recolor_crop_match_color_remove_background_and_animate_in_one_undo_step(self):
        hub = self.hub()
        hub.register()
        editor, refs = self.fixture(hub)
        library = editor.asset_library
        self.api.editor = editor      # The panel's finish goes through run_command on this editor.
        before = editor.project.to_dict()
        outcome = hub.finish(refs["sample_icon_source"], [{"op": "recolor", "color": "#ff8800"}], animate="pop-in")
        self.assertEqual(self.api.commands[-1][0], "asset.finish")
        derived = library.get(outcome["library_id"])
        self.assertEqual(derived["derived_from"], refs["sample_icon"], "an icon is recoloured from its SVG")
        self.assertEqual(derived["provenance"]["license"], "CC0")
        picture = library.path(derived["id"])
        self.assertEqual(pixel(picture, 256, 256)[:3], (0xff, 0x88, 0x00))
        self.assertEqual(pixel(picture, 2, 2)[3], 0, "transparent outside the shape")
        clip = editor.project.clip(outcome["clip_id"])
        self.assertEqual(clip.start_ms, 2000, "the animation starts at the playhead")
        instance = editor.project.source(clip.source_id)
        self.assertEqual(instance.graphic.template["id"], hub_module.load_templates()["pop-in"]["id"])
        self.assertEqual(instance.graphic.template["values"]["picture"], str(picture))
        layers = [s for s in instance.graphic.composition["sources"] if s["name"] == "Picture"]
        self.assertEqual(layers[0]["graphic"]["text"], str(picture), "the finished file is the template's picture")
        self.assertEqual(outcome["steps"], ["recolor #ff8800"])
        new_source = editor.project.source(outcome["source_id"])
        self.assertEqual(Path(new_source.path), picture.resolve())
        editor.undo()
        self.assertEqual(editor.project.to_dict(), before, "one undo step")
        editor.redo()
        self.assertIsNotNone(editor.project.clip(outcome["clip_id"]))

        photo = library.get(refs["sample_photo"])
        photo_source = editor.add_source(hub._source_record(library.path(photo["id"]), photo, "image"))
        cropped = hub.cmd_finish(editor, photo_source, ops=[{"op": "crop", "aspect": "1:1"}])
        self.assertEqual(hub_module.image_size(library.path(cropped["library_id"])), (360, 360))
        matched = hub.cmd_finish(editor, photo_source, ops=[{"op": "match_color", "at_ms": 1500}])
        self.assertEqual(self.api.render.calls[-1][0], 1500)
        red, green, blue, _alpha = pixel(library.path(matched["library_id"]), 10, 10)
        original = pixel(library.path(refs["sample_photo"]), 10, 10)
        self.assertGreater(red, original[0], "tinted toward the red frame")
        self.assertLess(green, original[1] + 1)

        hub.segment_image = lambda path: circle_mask(*hub_module.image_size(path))
        cut = hub.cmd_finish(editor, photo_source, ops=[{"op": "remove_background"}], animate="ken-burns",
                             duration_ms=4000)
        cut_path = library.path(cut["library_id"])
        self.assertEqual(pixel(cut_path, 320, 180)[3], 255, "the person stays")
        self.assertEqual(pixel(cut_path, 5, 5)[3], 0, "the background is gone")
        kb = editor.project.clip(cut["clip_id"])
        self.assertEqual(kb.duration_ms, 4000)
        try:
            import numpy
        except ImportError:
            numpy = None
        if numpy is not None:  # The core's segment_image answers a uint8 array (height x width, 255 = person).
            def array_mask(path):
                width, height = hub_module.image_size(path)
                mask = numpy.zeros((height, width), dtype=numpy.uint8)
                mask[height // 4: 3 * height // 4, width // 4: 3 * width // 4] = 255
                return mask
            hub.segment_image = array_mask
            boxed = hub.cmd_finish(editor, photo_source, ops=[{"op": "remove_background"}])
            self.assertEqual(pixel(library.path(boxed["library_id"]), 320, 180)[3], 255)
            self.assertEqual(pixel(library.path(boxed["library_id"]), 5, 5)[3], 0)

        def nobody(path):
            raise RuntimeError("no person found in this picture.")
        hub.segment_image = nobody
        with self.assertRaises(HubError) as caught:
            hub.cmd_finish(editor, photo_source, ops=[{"op": "remove_background"}])
        self.assertIn("No person found", str(caught.exception))
        hub.segment_image = lambda path: None
        with self.assertRaises(HubError) as caught:
            hub.cmd_finish(editor, photo_source, ops=[{"op": "remove_background"}])
        self.assertIn("No person found", str(caught.exception))
        animated = hub.cmd_finish(editor, photo_source, animate="icon-spin", start_ms=7000)
        self.assertEqual(animated["library_id"], refs["sample_photo"], "no step: the picture itself is animated")
        self.assertEqual(editor.project.clip(animated["clip_id"]).start_ms, 7000)

    def test_finish_refuses_nd_items_non_library_sources_and_empty_requests(self):
        hub = self.hub({"api.openverse.org/v1/images/": OPENVERSE_ND}, files={"lighthouse.png": PNG_BLUE})
        hub.register()
        editor, refs = self.fixture(hub)
        self.api.editor = editor
        nd = hub.search("lighthouse", kinds=["photo"], sources=["openverse"])[0]
        fetched = hub.fetch(nd, to="bin")
        self.assertIn("unchanged only", fetched["notes"])
        with self.assertRaises(HubError) as caught:
            hub.finish(fetched["source_id"], [{"op": "recolor", "color": "#ff0000"}])
        self.assertIn("no derivatives", str(caught.exception))
        animated = hub.finish(fetched["source_id"], [], animate="pop-in")
        self.assertTrue(animated["clip_id"], "an ND picture may still be animated unchanged")
        with self.assertRaises(HubError) as caught:
            hub.finish(refs["talk"], [{"op": "crop", "aspect": "16:9"}])
        self.assertIn("not a library picture", str(caught.exception))
        with self.assertRaises(HubError):
            hub.finish(refs["sample_icon_source"], [])
        with self.assertRaises(HubError):
            hub.finish(refs["sample_icon_source"], [{"op": "sharpen"}])
        with self.assertRaises(HubError):
            hub.finish(refs["sample_icon_source"], [], animate="wiggle")
        with self.assertRaises(HubError):
            hub.finish("missing-source", [{"op": "crop", "aspect": "16:9"}])


class CommandTests(HubTestCase):
    def test_every_command_example_runs_on_the_fixture_with_an_exact_undo(self):
        hub = self.hub()
        hub.register()
        self.assertIn("asset-hub", self.api.fixtures)
        for spec in hub.command_specs():
            with self.subTest(command=spec["id"]):
                for key in ("id", "title", "description", "use_when", "params", "result", "reversible", "destructive",
                            "goals", "handler", "example"):
                    self.assertIn(key, spec)
                self.assertTrue(spec["id"].startswith("asset."))
                for param in spec["params"]:
                    self.assertEqual(set(param) - {"default", "choices"}, {"name", "type", "required", "description"})
                example = spec["example"]
                self.assertEqual(example["fixture"], "asset-hub")
                editor, refs = self.api.fixtures["asset-hub"]()
                self.assertEqual(editor.playhead_ms, 2000)
                args = command_fixtures.resolve(example["args"], editor, refs)
                before = editor.project.to_dict()
                value = spec["handler"](editor, **args)
                after = editor.project.to_dict()
                if example["expect"] == "same":
                    self.assertEqual(after, before)
                    self.assertIsNotNone(value)
                else:
                    self.assertNotEqual(after, before, "the example changes the project")
                    editor.undo()
                    self.assertEqual(editor.project.to_dict(), before, "undo restores the project exactly")
                    editor.redo()
                    self.assertEqual(editor.project.to_dict(), after)
                if spec["id"] == "asset.search":
                    self.assertEqual({r["id"] for r in value}, {refs["sample_icon"], refs["sample_icon_raster"]},
                                     "the sample icon and its rasterized copy")
                    self.assertEqual({r["kind"] for r in value}, {"icon", "photo"})
                if spec["id"] == "asset.fetch":
                    self.assertTrue(value["clip_id"])
                    self.assertEqual(editor.project.clip(value["clip_id"]).start_ms, 2000)
                if spec["id"] == "asset.finish":
                    self.assertTrue(value["clip_id"])
                if spec["id"] == "asset.generate":
                    self.assertTrue(value["placeholder"])
                if spec["id"] == "asset.credits":
                    self.assertEqual(value, [], "CC0 samples need no credit")

    def test_fixture_refs_and_samples(self):
        hub = self.hub()
        editor, refs = hub.fixture()
        for name in ("sample_icon", "sample_photo", "sample_icon_source", "talk", "v1"):
            self.assertIn(name, refs)
        library = editor.asset_library
        self.assertEqual(library.get(refs["sample_icon"])["kind"], "icon")
        self.assertEqual(library.get(refs["sample_photo"])["kind"], "image")
        source = editor.project.source(refs["sample_icon_source"])
        self.assertEqual(source.media_type, "Image")
        self.assertEqual((source.width, source.height), (512, 512))
        self.assertEqual(editor.undo_count if hasattr(editor, "undo_count") else len(editor._undo), 0,
                         "the fixture starts with a clean history")
        names = {item["name"] for item in editor.template_store.list()}
        self.assertEqual(names, set(hub_module.TEMPLATE_NAMES.values()))
        for template in hub_module.load_templates().values():
            self.assertEqual(template_format.problems(template), [])
            self.assertEqual([p["key"] for p in template["parameters"]], ["picture", "length"])
            self.assertEqual(template["aspects"], ["16:9", "9:16"])
        licence = (PACKAGE_DIR / "samples" / "LICENCE.txt").read_text(encoding="utf-8")
        self.assertIn("CC0", licence)
        self.assertLess((PACKAGE_DIR / "samples" / "sample-photo.png").stat().st_size, 50_000)

    def test_templates_are_saved_once_and_ids_kept_in_settings(self):
        hub = self.hub()
        saved = hub.ensure_templates()
        self.assertEqual(sorted(saved), ["icon-spin", "ken-burns", "pop-in"])
        self.assertEqual(self.api.settings["template_ids"], saved)
        self.assertEqual(len(self.api.templates.saved), 3)
        hub.ensure_templates()
        self.assertEqual(len(self.api.templates.saved), 3, "present: not saved again")
        self.api.templates.delete(saved["pop-in"])
        again = hub.ensure_templates()
        self.assertEqual(len(self.api.templates.saved), 4, "a missing one is saved again")
        self.assertEqual(again["pop-in"], saved["pop-in"], "the bundled ids are fixed")
        self.assertEqual(hub.template_id("ken-burns"), saved["ken-burns"])
        with self.assertRaises(HubError):
            hub.template_id("wobble")
        for key in saved.values():
            self.assertTrue((self.api.templates.store.folder(key) / "preview.png").is_file())

    def test_free_tier_notice_and_search_terms(self):
        provider = ScriptedProvider([{"terms": ["city skyline night", "coffee cup close-up", "", "rain window"]}])
        self.api.providers = FakeProviders(provider, chosen="gemini")
        hub = self.hub()
        self.assertTrue(hub.needs_free_tier_notice())
        with self.assertRaises(HubError) as caught:
            hub.search_terms("We walked through the city at night and had a coffee.")
        self.assertIn("Google", str(caught.exception))
        self.assertEqual(provider.requests, [], "nothing is sent before the notice")
        hub.mark_free_tier_notice_shown()
        self.assertFalse(hub.needs_free_tier_notice())
        self.assertTrue(self.api.settings["free_tier_notice_shown"])
        terms = hub.search_terms("We walked through the city at night and had a coffee.", count=3)
        self.assertEqual(terms, ["city skyline night", "coffee cup close-up", "rain window"])
        self.assertIn("city at night", provider.requests[0][1])
        self.api.settings.clear()
        self.assertFalse(hub.needs_free_tier_notice("ollama"), "a local model needs no notice")
        with self.assertRaises(HubError):
            hub.search_terms("")

    def test_self_check_passes_on_the_stand_in_api_and_leaves_nothing_behind(self):
        host_sources = len(self.api.editor.project.sources)
        report = hub_module.run_self_check(self.api)
        self.assertTrue(report.get("ok"), report)
        detail = report["detail"]
        for words in ("fetched the sample icon", "recoloured it to #ffd400", "placeholder card", "credit line",
                      "3 finishing templates", "removed 4 library records"):
            self.assertIn(words, detail)
        self.assertEqual(self.api.asset_library.assets(), [], "what the check added is removed")
        self.assertEqual(len(self.api.editor.project.sources), host_sources, "the host's project is untouched")
        self.assertEqual(self.api.commands, [], "the check works on a scratch editor, not through the host")
        self.assertEqual(len(self.api.templates.list()), 3, "the finishing templates stay")
        self.assertEqual([p.name for p in (self.api.data_dir / "generated").iterdir()], [])
        self.api.secrets.set("gemini", "KEY")
        again = hub_module.run_self_check(self.api)
        self.assertTrue(again["ok"], "a stored key is never used by the check (offline)")


if __name__ == "__main__":
    unittest.main()
