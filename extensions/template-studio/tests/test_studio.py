"""The studio logic with a scripted provider and a stand-in ``api`` object: no real host, model or renderer.

The stand-in follows docs/EXTENSION_API_V2.md: ``templates`` (validate / save / list / get / delete / instantiate /
format_spec / examples), ``providers`` (list / choice / choose / make), ``render.frame``, ``run_command``,
``project_snapshot``, ``brand_kit``, ``data_dir``, ``settings``, ``run_job`` (runs the work at once), ``add_panel``,
``show_panel``, ``add_command``. Its validator is a small stand-in of the core's ``template_format.problems``: it
reports every problem as one list, which is all the studio relies on.
"""

from __future__ import annotations

from copy import deepcopy
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import unittest
import zlib

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PACKAGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PACKAGE_DIR.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

ASPECTS = ("16:9", "9:16", "1:1", "4:5")
KINDS = ("text", "color", "image", "number", "font", "duration", "repeater")
KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")


def tiny_png() -> bytes:
    """A valid 1x1 PNG (QPixmap reads it without complaint)."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\x15\x18\x1d")) + chunk(b"IEND", b""))


PNG = tiny_png()


def load_module(name: str):
    """Load a file of the package as the extension's own loader does (main.load_module)."""
    full = f"cutroom_extension_template_studio.{name}"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PACKAGE_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


studio = load_module("studio")


# ----------------------------------------------------------------------------- sample data
def graphic(kind: str, **fields) -> dict:
    base = {"kind": kind, "text": "", "x": 80, "y": 80, "width": 600, "height": 120, "color": "#ffffff",
            "background": "", "font_family": "Segoe UI", "font_size": 64, "bold": False, "italic": False,
            "fill_enabled": True, "composition": None}
    base.update(fields)
    return base


def source(ident: str, name: str, media_type: str = "Graphic", path: str = "", **fields) -> dict:
    record = {"id": ident, "path": path, "name": name, "media_type": media_type, "duration_ms": 3000,
              "has_video": True, "has_audio": False, "width": 1920, "height": 1080, "fps": 30.0, "graphic": None}
    record.update(fields)
    return record


def clip(ident: str, source_id: str, track_id: str, start_ms: int, duration_ms: int, **fields) -> dict:
    record = {"id": ident, "source_id": source_id, "track_id": track_id, "start_ms": start_ms, "in_ms": 0,
              "duration_ms": duration_ms, "effects": [], "parent_id": "", "is_group": False}
    record.update(fields)
    return record


def composition(width=1920, height=1080) -> dict:
    """A small inner project with a text layer "Title" and a bar "Bar"."""
    return {"format": "cutroom-local-project", "schema_version": 13, "timebase": "milliseconds", "id": "inner",
            "name": "Lower third", "width": width, "height": height, "fps": 30,
            "tracks": [{"id": "v1", "name": "V1", "kind": "Video"}, {"id": "v2", "name": "V2", "kind": "Video"}],
            "sources": [source("bar", "Bar", graphic=graphic("rectangle", color="#2358a8")),
                        source("title", "Title", graphic=graphic("text", text="Name"))],
            "clips": [clip("c-bar", "bar", "v1", 0, 4000), clip("c-title", "title", "v2", 0, 4000)],
            "markers": []}


def example_template(name: str, **fields) -> dict:
    template = {"format": "cutroom-template", "version": 2, "id": "tpl-0123456789ab", "name": name,
                "use_when": f"{name}: a speaker's name and role.", "tags": ["lower third"], "aspects": ["16:9"],
                "duration_ms": 4000,
                "parameters": [
                    {"key": "title", "kind": "text", "label": "Title", "default": "Name", "max_length": 80,
                     "targets": [{"layer": "Title", "property": "text"}]},
                    {"key": "accent", "kind": "color", "label": "Accent", "default": "#2358a8", "brand_role": "accent",
                     "targets": [{"layer": "Bar", "property": "color"}]}],
                "composition": composition(), "author": "test", "source": "generated"}
    template.update(fields)
    return template


EXAMPLES = [example_template("Lower third"), example_template("Numbered steps", tags=["steps"], id="tpl-0123456789ac")]
SPEC = ("FORMAT SPEC: a template is data; format cutroom-template version 2; parameters "
        "text/color/image/number/font/duration/repeater.")
KIT = {"name": "Channel kit",
       "colors": {"primary": "#1f6feb", "accent": "#ffd400", "background": "#101418", "text": "#ffffff",
                  "caption_highlight": "#ffd400"},
       "fonts": {"heading": {"family": "Segoe UI"}, "body": {"family": "Segoe UI"}, "caption": {"family": "Segoe UI"}},
       "logos": {"primary": {"file": "logo.png"}, "light": None, "dark": None, "icon": None}}


def sequence_project() -> dict:
    """A sequence with a title, a box, a logo picture and a group with a child, for Save Selection."""
    data = composition()
    data["id"] = "seq"
    data["name"] = "Sequence 1"
    data["sources"] = [source("bar", "Box", graphic=graphic("rectangle", color="#2358a8")),
                       source("title", "Title", graphic=graphic("text", text="Hello", color="#ffcc00",
                                                                 font_family="Georgia")),
                       source("logo", "Logo", media_type="Image", path=""),
                       source("sub", "Subtitle", graphic=graphic("text", text="Below")),
                       source("other", "Elsewhere", graphic=graphic("text", text="Not selected"))]
    data["tracks"] = [{"id": "v1", "name": "V1", "kind": "Video"}, {"id": "v2", "name": "V2", "kind": "Video"},
                      {"id": "v3", "name": "V3", "kind": "Video"}]
    data["clips"] = [clip("c-bar", "bar", "v1", 2000, 4000), clip("c-title", "title", "v2", 2000, 4000),
                     clip("c-logo", "logo", "v3", 3000, 2000), clip("c-group", "bar", "v3", 5000, 1000, is_group=True),
                     clip("c-sub", "sub", "v2", 5000, 1000, parent_id="c-group"),
                     clip("c-other", "other", "v1", 9000, 1000)]
    return data


# ----------------------------------------------------------------------------- the stand-in api
def problems_of(template) -> list:
    """A stand-in of template_format.problems: every problem, one list."""
    if not isinstance(template, dict):
        return ["Not a template."]
    problems = []
    if template.get("format") != "cutroom-template":
        problems.append("format must be cutroom-template.")
    if template.get("version") != 2:
        problems.append("version must be 2.")
    name = template.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80:
        problems.append("name must be 1-80 characters.")
    use_when = template.get("use_when")
    if not isinstance(use_when, str) or not use_when.strip() or len(use_when) > 400:
        problems.append("use_when must be 1-400 characters.")
    aspects = template.get("aspects")
    if not isinstance(aspects, list) or not aspects or any(a not in ASPECTS for a in aspects):
        problems.append("aspects must be a nonempty subset of 16:9, 9:16, 1:1, 4:5.")
    duration = template.get("duration_ms")
    if type(duration) is not int or not 500 <= duration <= 600000:
        problems.append("duration_ms must be 500-600000.")
    inner = template.get("composition")
    layers = []
    if not isinstance(inner, dict) or not isinstance(inner.get("clips"), list) or not inner["clips"]:
        problems.append("composition must be an inner project with at least one clip.")
    else:
        layers = [s.get("name") for s in inner.get("sources", [])]
        if len(set(layers)) != len(layers):
            problems.append("layer names used as targets must be unique.")
    parameters = template.get("parameters")
    if not isinstance(parameters, list):
        problems.append("parameters must be a list.")
        return problems
    keys = []
    for index, parameter in enumerate(parameters):
        if (not isinstance(parameter, dict) or not isinstance(parameter.get("key"), str)
                or not KEY.fullmatch(parameter["key"])):
            problems.append(f"parameter {index + 1}: a key [a-z][a-z0-9_]* is required.")
            continue
        keys.append(parameter["key"])
        if parameter.get("kind") not in KINDS:
            problems.append(f"parameter {parameter['key']}: unknown kind {parameter.get('kind')!r}.")
        for target in parameter.get("targets", []):
            if not isinstance(target, dict) or target.get("layer") not in layers:
                layer = target.get("layer") if isinstance(target, dict) else target
                problems.append(f"parameter {parameter['key']}: target layer {layer!r} is not in the composition.")
    if len(set(keys)) != len(keys):
        problems.append("parameter keys must be unique.")
    return problems


class FakeTemplates:
    def __init__(self):
        self.saved: dict[str, dict] = {}
        self.deleted: list[str] = []
        self.save_calls: list[dict] = []
        self.problem_rule = problems_of

    def validate(self, template):
        return self.problem_rule(template)

    def save(self, template, assets=None, fonts=None, preview=None):
        problems = self.validate(template)
        if problems:
            raise ValueError("\n".join(problems))
        ident = template.get("id") or f"tpl-{len(self.saved) + 1:012x}"
        self.saved[ident] = deepcopy(template) | {"id": ident}
        self.save_calls.append({"id": ident, "assets": dict(assets or {}), "fonts": dict(fonts or {}),
                                "preview": preview})
        return ident

    def list(self):
        return [{"id": t["id"], "name": t["name"], "use_when": t["use_when"]} for t in self.saved.values()]

    def get(self, ident):
        if ident not in self.saved:
            raise ValueError("No such template.")
        return deepcopy(self.saved[ident])

    def delete(self, ident):
        if ident not in self.saved:
            raise ValueError("No such template.")
        del self.saved[ident]
        self.deleted.append(ident)

    def instantiate(self, template_or_id, values, aspect=""):
        template = self.saved[template_or_id] if isinstance(template_or_id, str) else template_or_id
        inner = deepcopy(template["composition"])
        inner["instance_values"] = dict(values)
        inner["instance_aspect"] = aspect
        return inner

    def format_spec(self):
        return SPEC

    def examples(self):
        return deepcopy(EXAMPLES)


class ScriptedProvider:
    """Answers in order; records every request."""

    id = "scripted"
    model = "test"

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests: list[tuple[str, str, dict]] = []

    def complete_json(self, system, prompt, schema):
        self.requests.append((system, prompt, schema))
        if not self.answers:
            raise ValueError("The scripted provider has no more answers.")
        return deepcopy(self.answers.pop(0))


class FakeProviders:
    def __init__(self, scripted=None):
        self.scripted = scripted
        self.choices: dict[str, dict] = {}
        self.providers = [{"id": "ollama", "title": "Ollama", "leaves_pc": False, "configured": False},
                          {"id": "claude", "title": "Claude", "leaves_pc": True, "configured": True}]
        self.make_calls = 0

    def list(self):
        return deepcopy(self.providers)

    def choice(self, task="plan"):
        return dict(self.choices.get(task, {}))

    def choose(self, task, provider_id, model="", endpoint=""):
        self.choices[task] = {"provider": provider_id, "model": model, "endpoint": endpoint}

    def make(self, task="plan"):
        self.make_calls += 1
        if self.scripted is None:
            raise ValueError("No model is configured for Template Studio.")
        return self.scripted


class FakeRender:
    def __init__(self):
        self.calls = []

    def frame(self, project_dict, at_ms, out_png, height=270):
        self.calls.append((deepcopy(project_dict), at_ms, Path(out_png), height))
        Path(out_png).parent.mkdir(parents=True, exist_ok=True)
        Path(out_png).write_bytes(PNG)
        return Path(out_png)


class FakeProject:
    """A snapshot like the editor's Project: attributes plus to_dict()."""

    def __init__(self, data: dict):
        self.data = data
        self.width, self.height = data["width"], data["height"]
        self.clips = data["clips"]

    def to_dict(self):
        return deepcopy(self.data)


class FakeAPI:
    api_version = 2
    app_version = "0.5.0"

    def __init__(self, data_dir: Path, *, scripted=None, project: dict | None = None, kit=KIT):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.templates = FakeTemplates()
        self.providers = FakeProviders(scripted)
        self.render = FakeRender()
        self.settings: dict = {}
        self.commands: list[tuple[str, dict]] = []
        self.panels: list[tuple[str, str]] = []
        self.menu: list[str] = []
        self.shown: list[str] = []
        self.jobs: list[str] = []
        self.status: list[str] = []
        self.project = FakeProject(project) if project is not None else None
        self.kit = kit
        self.log = logging.getLogger("test.template-studio")

    def project_snapshot(self):
        if self.project is None:
            raise ValueError("No project is open.")
        return self.project

    def brand_kit(self):
        return deepcopy(self.kit)

    def run_command(self, command_id, args):
        self.commands.append((command_id, deepcopy(args)))
        return "clip-1"

    def run_job(self, work, done, failed=None, label=""):
        """Runs the work at once (the tests have no worker thread)."""
        self.jobs.append(label)

        class Cancel:
            def is_set(self):
                return False
        try:
            result = work(Cancel(), lambda text: None)
        except Exception as error:  # The app reports a failed job through failed(message).
            if failed is None:
                raise
            failed(str(error))
            return
        done(result)

    def add_panel(self, key, title, factory):
        self.panels.append((key, title))

    def show_panel(self, key):
        self.shown.append(key)

    def add_command(self, title, callback, shortcut=None):
        self.menu.append(title)

    def show_status(self, text):
        self.status.append(text)


# ----------------------------------------------------------------------------- tests
class StudioTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="template-studio-")
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def api(self, answers=None, project=None) -> FakeAPI:
        scripted = ScriptedProvider(answers) if answers is not None else None
        return FakeAPI(self.root / "data", scripted=scripted, project=project)

    def test_first_answer_with_two_problems_is_corrected_in_round_two_and_saved(self):
        bad = example_template("Lower third")
        del bad["use_when"]
        bad["aspects"] = ["4:3"]
        good = example_template("Lower third")
        api = self.api([bad, good], project=sequence_project())
        result = studio.Studio(api).generate("a lower third with the speaker's name")
        self.assertEqual(result.rounds, 1, "one correction round after the first answer")
        self.assertEqual(result.problems, [])
        self.assertEqual(result.template["use_when"], good["use_when"])
        provider = api.providers.scripted
        self.assertEqual(len(provider.requests), 2)
        first_system, first_prompt, schema = provider.requests[0]
        self.assertIn("one JSON object only", first_system)
        self.assertIn(SPEC, first_prompt)
        self.assertIn("a lower third with the speaker's name", first_prompt)
        self.assertEqual(schema["properties"]["format"]["enum"], ["cutroom-template"])
        self.assertIn("composition", schema["required"])
        second_prompt = provider.requests[1][1]
        self.assertIn("use_when must be 1-400 characters.", second_prompt)
        self.assertIn("aspects must be a nonempty subset", second_prompt)
        self.assertIn("whole corrected template", second_prompt)
        self.assertIn('"4:3"', second_prompt, "the previous template travels with the problems")
        self.assertEqual(result.log[0], "First answer: 2 problem(s)")
        self.assertEqual(result.log[-1], "Round 1: valid")
        ident = studio.Studio(api).approve(result.template, name="Name bar", use_when="A speaker's name.")
        saved = api.templates.saved[ident]
        self.assertNotEqual(ident, "tpl-0123456789ab", "a generated template never reuses an example's id")
        self.assertEqual(saved["name"], "Name bar")
        self.assertEqual(saved["author"], f"Template Studio {studio.VERSION}")
        self.assertEqual(saved["source"], "generated")

    def test_gives_up_after_three_correction_rounds(self):
        bad = example_template("Lower third", aspects=["4:3"])
        api = self.api([bad, bad, bad, bad, bad])
        result = studio.Studio(api).generate("anything")
        self.assertEqual(result.rounds, studio.MAX_ROUNDS)
        self.assertEqual(len(api.providers.scripted.requests), studio.MAX_ROUNDS + 1)
        self.assertTrue(result.problems)
        self.assertIn("Gave up", result.log[-1])
        with self.assertRaises(studio.StudioError):
            studio.Studio(api).approve(result.template)
        self.assertEqual(api.templates.saved, {}, "only approved, valid templates enter the library")

    def test_refine_with_feedback_sends_the_previous_template_and_returns_the_corrected_one(self):
        previous = example_template("Lower third")
        changed = example_template("Lower third, blue")
        changed["parameters"][1]["default"] = "#0000ff"
        api = self.api([changed])
        result = studio.Studio(api).refine(previous, "make the bar blue", description="a lower third")
        prompt = api.providers.scripted.requests[0][1]
        self.assertIn("make the bar blue", prompt)
        self.assertIn(json.dumps(previous, ensure_ascii=False), prompt)
        self.assertIn("a lower third", prompt)
        self.assertIn("whole corrected template", prompt)
        self.assertEqual(result.problems, [])
        self.assertEqual(result.template["parameters"][1]["default"], "#0000ff")
        with self.assertRaises(studio.StudioError):
            studio.Studio(api).refine(previous, "   ")

    def test_copy_prompt_contains_the_spec_both_examples_the_description_and_the_answer_rule(self):
        api = self.api(project=sequence_project())
        text = studio.Studio(api).copy_prompt("four steps on a wave")
        self.assertIn(SPEC, text)
        self.assertIn("Example 1: Lower third", text)
        self.assertIn("Example 2: Numbered steps", text)
        self.assertIn("four steps on a wave", text)
        self.assertIn("Answer with one JSON file only", text)
        self.assertIn("Aspect 16:9, 1920x1080", text)
        self.assertIn("colour role accent: #ffd400", text, "the Brand Kit's roles are in the prompt")
        self.assertIn("logo roles with a picture: primary", text)
        self.assertEqual(api.providers.make_calls, 0, "Copy Prompt never asks a model")

    def test_prompt_without_project_or_kit_still_works(self):
        api = self.api()
        api.kit = None
        text = studio.Studio(api).copy_prompt("x")
        self.assertIn("no Brand Kit", text)
        self.assertIn("Aspect 16:9", text)
        vertical = studio.aspect_of(1080, 1920)
        self.assertEqual(vertical, "9:16")
        self.assertEqual(studio.aspect_of(1080, 1350), "4:5")

    def test_upload_of_a_bad_file_reports_the_problems(self):
        api = self.api()
        s = studio.Studio(api)
        not_json = self.root / "answer.json"
        not_json.write_text("Here is your template: {oops", encoding="utf-8")
        result = s.upload(not_json)
        self.assertEqual(len(result.problems), 1)
        self.assertIn("JSON", result.problems[0])
        with_code = self.root / "code.json"
        bad = example_template("Scripted", aspects=["4:3"])
        bad["script"] = "import os"
        with_code.write_text(json.dumps(bad), encoding="utf-8")
        result = s.upload(with_code)
        self.assertEqual(len(result.problems), 2)
        self.assertIn("Unknown top-level keys", result.problems[0])
        self.assertIn("script", result.problems[0])
        self.assertIn("aspects", result.problems[1])
        huge = self.root / "huge.json"
        huge.write_bytes(b"{" + b" " * (studio.MAX_TEMPLATE_BYTES + 1) + b"}")
        result = s.upload(huge)
        self.assertIn("at most 2 MB", result.problems[0])
        good = self.root / "good.json"
        good.write_text("```json\n" + json.dumps(example_template("From a chatbot")) + "\n```", encoding="utf-8")
        result = s.upload(good)
        self.assertEqual(result.problems, [])
        self.assertEqual(result.template["name"], "From a chatbot")
        with self.assertRaises(studio.StudioError):
            s.upload(self.root / "missing.json")

    def test_parse_answer_tolerates_wrapping_and_text_fields(self):
        template = example_template("Wrapped")
        self.assertEqual(studio.parse_answer({"template": template})["name"], "Wrapped")
        self.assertEqual(studio.parse_answer("Sure!\n```json\n" + json.dumps(template) + "\n```")["name"], "Wrapped")
        text_fields = dict(template, version="2", duration_ms="4000", tags="a, b",
                           composition=json.dumps(template["composition"]))
        parsed = studio.parse_answer(text_fields)
        self.assertEqual(parsed["version"], 2)
        self.assertEqual(parsed["duration_ms"], 4000)
        self.assertEqual(parsed["tags"], ["a", "b"])
        self.assertIsInstance(parsed["composition"], dict)
        with self.assertRaises(studio.StudioError):
            studio.parse_answer("[1, 2]")

    def test_save_selection_declares_the_parameters(self):
        project = sequence_project()
        logo = self.root / "logo.png"
        logo.write_bytes(PNG)
        project["sources"][2]["path"] = str(logo)
        api = self.api(project=project)
        result = studio.Studio(api).from_selection(api.project_snapshot(),
                                                   ["c-bar", "c-title", "c-logo", "c-group"], name="Intro card")
        self.assertEqual(result.problems, [])
        template = result.template
        self.assertEqual(template["source"], "selection")
        self.assertEqual(template["aspects"], ["16:9"])
        self.assertEqual(template["duration_ms"], 4000, "the clips span 2000-6000 ms, moved to start at 0")
        keys = [p["key"] for p in template["parameters"]]
        self.assertEqual(keys, ["box_color", "title_text", "title_color", "title_font", "subtitle_text",
                                "subtitle_color", "subtitle_font", "logo", "length"])
        by_key = {p["key"]: p for p in template["parameters"]}
        self.assertEqual(by_key["title_text"], {"key": "title_text", "kind": "text", "label": "Title text",
                                                "default": "Hello", "max_length": 400,
                                                "targets": [{"layer": "Title", "property": "text"}]})
        self.assertEqual(by_key["title_color"]["default"], "#ffcc00")
        self.assertEqual(by_key["title_font"]["default"], "Georgia")
        self.assertEqual(by_key["title_font"]["targets"], [{"layer": "Title", "property": "font_family"}])
        self.assertEqual(by_key["box_color"]["targets"], [{"layer": "Box", "property": "color"}])
        self.assertEqual(by_key["logo"]["kind"], "image")
        self.assertEqual(by_key["logo"]["default"], "logo.png")
        self.assertEqual(by_key["logo"]["targets"], [{"layer": "Logo", "property": "path"}])
        self.assertEqual(result.assets, {"logo.png": logo})
        self.assertEqual(by_key["length"], {"key": "length", "kind": "duration", "label": "Duration", "default": 4000,
                                            "min": 500, "max": 600000})
        inner = template["composition"]
        self.assertEqual(sorted(c["id"] for c in inner["clips"]), ["c-bar", "c-group", "c-logo", "c-sub", "c-title"],
                         "the group's child comes along; the unselected clip stays out")
        self.assertEqual(min(c["start_ms"] for c in inner["clips"]), 0)
        self.assertEqual(next(c for c in inner["clips"] if c["id"] == "c-sub")["parent_id"], "c-group")
        self.assertEqual(sorted(s["id"] for s in inner["sources"]), ["bar", "logo", "sub", "title"])
        self.assertEqual(inner["name"], "Intro card")
        self.assertNotEqual(inner["id"], "seq")
        ident = studio.Studio(api).approve(template, preview=None, assets=result.assets)
        self.assertEqual(api.templates.save_calls[-1]["assets"], {"logo.png": logo})
        self.assertEqual(api.templates.saved[ident]["source"], "selection")

    def test_save_selection_of_one_composition_clip_uses_its_inner_project(self):
        project = sequence_project()
        inner = composition()
        inner["sources"].append(source("title2", "Title", graphic=graphic("text", text="Twin")))
        inner["clips"].append(clip("c-twin", "title2", "v1", 0, 4000))
        project["sources"].append(source("comp", "Nested", graphic=graphic("composition", composition=inner)))
        project["clips"].append(clip("c-comp", "comp", "v3", 7000, 4000))
        api = self.api(project=project)
        result = studio.Studio(api).from_selection(api.project_snapshot(), ["c-comp"], name="Nested card")
        self.assertEqual(result.problems, [])
        names = [s["name"] for s in result.template["composition"]["sources"]]
        self.assertEqual(names, ["Bar", "Title", "Title 2"], "duplicate layer names are numbered for the targets")
        keys = [p["key"] for p in result.template["parameters"]]
        self.assertIn("title_2_text", keys)
        with self.assertRaises(studio.StudioError):
            studio.Studio(api).from_selection(api.project_snapshot(), [])

    def test_preview_renders_the_middle_frame_of_the_instance(self):
        api = self.api()
        out = self.root / "preview.png"
        path = studio.Studio(api).preview(example_template("Lower third"), out)
        self.assertTrue(path.is_file())
        inner, at_ms, _out, height = api.render.calls[0]
        self.assertEqual(at_ms, 2000)
        self.assertEqual(height, 270)
        self.assertEqual(inner["instance_values"], {"title": "Name", "accent": "#2358a8"})
        self.assertEqual(inner["instance_aspect"], "16:9")

    def test_phase_b_vision_slot_is_a_no_op(self):
        api = self.api()
        template = example_template("Lower third")
        before = deepcopy(template)
        remarks = studio.Studio(api).vision_review(template, self.root / "preview.png")
        self.assertEqual(remarks, [])
        self.assertEqual(template, before)
        self.assertEqual(api.providers.make_calls, 0, "no model is consulted until Phase B")

    def test_insert_after_saving_runs_the_template_insert_command(self):
        api = self.api()
        self.assertEqual(studio.Studio(api).insert("tpl-000000000001"), "clip-1")
        self.assertEqual(api.commands, [("template.insert", {"template_id": "tpl-000000000001"})])

    def test_self_check_without_a_model_uses_the_example_then_saves_and_deletes(self):
        api = self.api()
        report = studio.run_self_check(api)
        self.assertTrue(report["ok"], report)
        self.assertIn("built-in example", report["detail"])
        self.assertIn("deleted", report["detail"])
        self.assertEqual(api.templates.saved, {}, "the self-check leaves no template behind")
        self.assertEqual(len(api.templates.deleted), 1)
        self.assertEqual(api.providers.make_calls, 0)
        self.assertFalse((api.data_dir / "self-check-preview.png").exists())

    def test_self_check_uses_a_local_model_only_when_asked_and_falls_back_when_it_fails(self):
        api = self.api(["not a template"])
        api.providers.providers[0]["configured"] = True
        api.providers.choose(studio.TASK, "ollama")
        report = studio.run_self_check(api)
        self.assertTrue(report["ok"], report)
        self.assertEqual(api.providers.make_calls, 0, "without the setting the example answers, no model starts")
        api.settings["self_check_uses_model"] = True
        report = studio.run_self_check(api)
        self.assertTrue(report["ok"], report)
        self.assertEqual(api.providers.make_calls, 1)
        self.assertIn("failed", report["detail"])
        self.assertIn("built-in example", report["detail"])
        api = self.api()
        api.settings["self_check_uses_model"] = True
        api.providers.choose(studio.TASK, "claude")  # Configured but leaves the PC: never used by the Self-Test.
        report = studio.run_self_check(api)
        self.assertTrue(report["ok"], report)
        self.assertEqual(api.providers.make_calls, 0)

    def test_generation_needs_a_description_and_a_model(self):
        api = self.api()
        with self.assertRaises(studio.StudioError):
            studio.Studio(api).generate("   ")
        with self.assertRaises(ValueError):
            studio.Studio(api).generate("a title")  # No model: the api's error reaches the panel.


class EntryTests(unittest.TestCase):
    def test_activate_adds_the_panel_and_the_two_commands(self):
        main = load_module("main")
        with tempfile.TemporaryDirectory(prefix="template-studio-") as directory:
            api = FakeAPI(Path(directory))
            main.activate(api)
            self.assertEqual(api.panels, [("studio", "Template Studio")])
            self.assertEqual(api.menu, ["Open Template Studio", "Save Selection as Template..."])
            report = main.self_check(api)
            self.assertTrue(report["ok"], report)

    def test_manifest_matches_version_and_declares_the_permissions(self):
        manifest = json.loads((PACKAGE_DIR / "extension.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], (PACKAGE_DIR / "VERSION").read_text(encoding="utf-8").strip())
        self.assertEqual(manifest["api_version"], 2)
        self.assertEqual(manifest["cutroom_versions"], ">=0.5.0,<1.0")
        import extensions
        from version import APP_VERSION
        self.assertTrue(extensions.version_allowed(manifest["cutroom_versions"], APP_VERSION),
                        f"this Cutroom ({APP_VERSION}) must be able to install the extension")
        self.assertTrue(manifest["self_check"])
        self.assertEqual(manifest["permissions"], ["commands", "read_project", "edit_project", "templates",
                                                   "model_providers", "render", "panel", "background_jobs"])


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_generate_refine_and_approve_through_the_panel(self):
        panel_module = load_module("panel")
        with tempfile.TemporaryDirectory(prefix="template-studio-") as directory:
            changed = example_template("Lower third, blue")
            api = FakeAPI(Path(directory), scripted=ScriptedProvider([example_template("Lower third"), changed]),
                          project=sequence_project())
            panel = panel_module.TemplateStudioPanel(api, studio.Studio(api))
            try:
                self.assertEqual([panel.models.itemData(i) for i in range(panel.models.count())], ["ollama", "claude"])
                panel.models.setCurrentIndex(1)
                self.assertEqual(api.providers.choice(studio.TASK)["provider"], "claude")
                panel.description.setPlainText("a lower third")
                panel.generate()
                self.assertEqual(api.jobs, ["Generating the template"])
                self.assertEqual(panel.result.problems, [])
                self.assertEqual(panel.name.text(), "Lower third")
                self.assertTrue(panel.result.preview.is_file(), "the preview was rendered into data_dir")
                self.assertTrue(panel.approve_button.isEnabled())
                panel.feedback.setText("make the bar blue")
                panel.refine()
                self.assertEqual(panel.result.template["name"], "Lower third, blue")
                panel.name.setText("Blue bar")
                panel.insert_after.setChecked(True)
                panel.approve()
                self.assertEqual(len(api.templates.saved), 1)
                saved = next(iter(api.templates.saved.values()))
                self.assertEqual(saved["name"], "Blue bar")
                self.assertEqual(api.commands[0][0], "template.insert")
                self.assertEqual(api.commands[0][1]["template_id"], saved["id"])
                panel.copy_prompt()
                from PySide6.QtWidgets import QApplication
                self.assertIn(SPEC, QApplication.clipboard().text())
                panel.save_selection(name="From the sequence")
                self.assertEqual(panel.result.template["source"], "selection")
                self.assertEqual(panel.result.template["name"], "From the sequence")
            finally:
                panel.deleteLater()
                self.app.processEvents()

    def test_a_vision_model_looks_at_the_preview_and_its_remarks_are_fixed_once(self):
        """Phase B: with a vision model (Model Settings > Vision) the panel shows the template only after the model
        looked at its preview; what it saw goes back to the text model as one refinement. Without one nothing is
        asked (the vision provider is made on the UI thread, before the job)."""
        panel_module = load_module("panel")

        class Seeing:
            supports_images = True

            def __init__(self, problems):
                self.problems, self.calls = list(problems), []

            def complete_json(self, system, prompt, schema, images=None):
                self.calls.append((prompt, schema, list(images or [])))
                return {"problems": self.problems}

        with tempfile.TemporaryDirectory(prefix="template-studio-") as directory:
            fixed = example_template("Lower third, larger text")
            scripted = ScriptedProvider([example_template("Lower third"), fixed])
            api = FakeAPI(Path(directory), scripted=scripted, project=sequence_project())
            seeing = Seeing(["The role line is too small to read."])
            plain_make = api.providers.make
            api.providers.make = lambda task="plan": seeing if task == "vision" else plain_make(task)
            panel = panel_module.TemplateStudioPanel(api, studio.Studio(api))
            try:
                panel.models.setCurrentIndex(1)
                panel.description.setPlainText("a lower third")
                panel.generate()
                self.assertEqual(len(seeing.calls), 1, "One look at the preview")
                prompt, schema, images = seeing.calls[0]
                self.assertEqual(len(images), 1)
                self.assertTrue(Path(images[0]).is_file())
                self.assertEqual(schema, studio.REVIEW_SCHEMA)
                self.assertEqual(len(scripted.requests), 2, "The remarks went back as one refinement")
                self.assertIn("The role line is too small to read.", scripted.requests[1][1])
                self.assertEqual(panel.result.template["name"], "Lower third, larger text")
                self.assertTrue(panel.result.preview.is_file())
                self.assertIn("The vision model saw: The role line is too small to read.", panel.log.toPlainText())
                seeing.problems = []
                scripted.answers = [example_template("Lower third")]
                panel.generate()
                self.assertEqual(len(seeing.calls), 2)
                self.assertEqual(len(scripted.requests), 3, "Nothing seen: no refinement")
            finally:
                panel.deleteLater()
                self.app.processEvents()
        self.assertEqual(studio.Studio(FakeAPI(Path(tempfile.gettempdir()))).vision_review({}, None), [])

    def test_the_self_check_runs_without_a_vision_model_and_asks_nothing(self):
        """Plan v2 B6 (row 10): the fixed-rule self-check's remarks are in the log and the status without any
        vision model, and no extra model call is made for them."""
        panel_module = load_module("panel")
        with tempfile.TemporaryDirectory(prefix="template-studio-") as directory:
            scripted = ScriptedProvider([example_template("Lower third")])
            api = FakeAPI(Path(directory), scripted=scripted, project=sequence_project())
            panel = panel_module.TemplateStudioPanel(api, studio.Studio(api))
            try:
                panel.models.setCurrentIndex(1)
                panel.description.setPlainText("a lower third")
                panel.generate()
                self.assertEqual(len(scripted.requests), 1, "No refinement without a vision model")
                log = panel.log.toPlainText()
                self.assertIn("Self-check: Text layer 'Title' reaches into the edge margin", log)
                self.assertEqual(len(panel.result.remarks), 1)
                self.assertIn("1 remark(s)", panel.status.text())
                self.assertTrue(panel.approve_button.isEnabled(), "Remarks never block approval")
            finally:
                panel.deleteLater()
                self.app.processEvents()


def reviewed(*, title=None, bar=None, extra=None, parameters=None, fonts=None, values=None):
    """layout_review of the example template with some fields of its title / bar changed."""
    template = example_template("Lower third")
    sources = {source["id"]: source for source in template["composition"]["sources"]}
    sources["title"]["graphic"].update({"x": 200, "y": 860, "width": 900, "height": 100, **(title or {})})
    sources["bar"]["graphic"].update({"x": 180, "y": 840, "width": 1000, "height": 140, **(bar or {})})
    if extra:
        template["composition"]["sources"].append(source("note", "Note", graphic=graphic("text", **extra)))
        template["composition"]["clips"].append(clip("c-note", "note", "v2", 1000, 2000))
    if parameters is not None:
        template["parameters"] = parameters
    return studio.layout_review(template, values, fonts=fonts)


class LayoutReviewTests(unittest.TestCase):
    """The fixed rules: safe area, picture bounds, 28 px, 4.5:1 contrast, overlaps, empty text, fonts."""

    def test_a_clean_lower_third_has_no_remarks(self):
        self.assertEqual(reviewed(fonts=["Segoe UI", "Arial"]), [])

    def test_the_example_reaches_into_the_edge_margin(self):
        remarks = studio.layout_review(example_template("Lower third"))
        self.assertEqual(len(remarks), 1, remarks)
        self.assertIn("keep it 96 px from the left and right and 54 px from the top and bottom", remarks[0])

    def test_small_text_low_contrast_outside_and_empty(self):
        remarks = reviewed(title={"font_size": 20, "color": "#3a6ab8"})
        self.assertTrue(any("20 px at 1080p" in item for item in remarks), remarks)
        self.assertTrue(any("contrast with the shape 'Bar' behind it" in item for item in remarks), remarks)
        own_box = reviewed(title={"color": "#777777", "background": "#888888"})
        self.assertTrue(any("contrast with its box" in item for item in own_box), own_box)
        outside = reviewed(title={"x": 2500})
        self.assertTrue(any("is outside the picture" in item for item in outside), outside)
        empty = reviewed(parameters=[], title={"text": "  "})
        self.assertTrue(any("has no words" in item for item in empty), empty)

    def test_parameter_values_are_checked_not_only_the_layer_fields(self):
        parameters = [{"key": "title_color", "kind": "color", "label": "Colour", "default": "#2a5ab0",
                       "targets": [{"layer": "Title", "property": "color"}]}]
        remarks = reviewed(parameters=parameters)
        self.assertTrue(any("contrast" in item for item in remarks), remarks)
        self.assertEqual(reviewed(parameters=parameters, values={"title_color": "#ffffff"}), [])

    def test_two_texts_covering_each_other_and_a_missing_font(self):
        remarks = reviewed(extra={"text": "Role", "x": 300, "y": 870, "width": 600, "height": 80})
        self.assertTrue(any("'Title' and 'Note' cover each other" in item for item in remarks), remarks)
        apart = reviewed(extra={"text": "Role", "x": 300, "y": 300, "width": 600, "height": 80})
        self.assertFalse(any("cover each other" in item for item in apart), apart)
        fonts = reviewed(fonts=["Arial"])
        self.assertTrue(any("'Segoe UI', which is not installed" in item for item in fonts), fonts)
        self.assertEqual(studio.layout_review({"name": "no composition"}), [])
        self.assertAlmostEqual(studio.contrast("#ffffff", "#000000"), 21.0, places=3)
        self.assertIsNone(studio.contrast("white", "#000000"))


if __name__ == "__main__":
    unittest.main()
