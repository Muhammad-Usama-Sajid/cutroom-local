"""hyperframes_maker: Vidu makes a new animation as a HyperFrames page with Claude (the owner, 20 Nov 2026, decision
83: "Connect HyperFrames now, not last"). No Node and no network here: a scripted model, a runner that finds the
pages through the real engines.find_projects but writes a stand-in render, and fake frame facts. The real run is
skipped unless CUTROOM_REAL_HYPERFRAMES=1."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import animation_maker
import engines
import hyperframes_maker as maker

GOOD_JS = '''// Three numbered steps tick on, one by one, on a glass card.
function draw(t, v, k) {
  const cw = v.size * k.W;
  const alpha = k.fade(t, k.D, 280, 240);
  k.box(k.$(".card"), { x: v.x * k.W, y: v.y * k.H, w: cw, h: 0.4 * cw, radius: 0.03 * cw,
    fill: k.rgba("#0f1013", 0.86), opacity: alpha });
  k.text(k.$(".title"), v.words, { px: 0.06 * cw, x: v.x * k.W, y: v.y * k.H, color: "#ffffff", room: 0.86 * cw,
    opacity: alpha });
}
'''
GOOD_HTML = ('<div class="card"></div><div class="title"></div>'
             '<svg viewBox="0 0 10 10" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="g">'
             '<stop offset="0" stop-color="#2f7bf6"/></linearGradient></defs><rect fill="url(#g)" width="4" '
             'height="4"/></svg>')
GOOD_CSS = ".title { letter-spacing: 0.02em; } .card { fill: url(#g); }"
GOOD_PROPS = {"words": "Plan|Film|Post", "label": "Three steps", "size": 0.62, "x": 0.5, "y": 0.66,
              "accent": "#2f7bf6", "fontFamily": "", "staggerMs": 150}


def good_answer(**changes):
    answer = {"name": "StepTicks", "html": GOOD_HTML, "css": GOOD_CSS, "js": GOOD_JS, "props": dict(GOOD_PROPS),
              "duration_frames": 75, "why": "The three steps are the advice."}
    answer.update(changes)
    return answer


class Provider:
    """Hands out the queued answers in order and keeps every request."""

    reports_progress = False

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def complete_json(self, system, prompt, schema, **kwargs):
        self.calls.append({"system": system, "prompt": prompt, "schema": schema, **kwargs})
        if not self.answers:
            raise AssertionError("More requests than answers")
        return self.answers.pop(0)


class StandInRunner(engines.EngineRunner):
    """The real runner's finding (engines.find_projects on a fake engine folder: the collection's pages) with a
    stand-in render instead of Node."""

    def __init__(self, root, output_dir, *, fail: str = ""):
        super().__init__([root], node="node.exe", output_dir=output_dir)
        self.fail = fail
        self.renders = []
        self.last_log = ["Streaming frame 1/75", "TypeError: v.words.split is not a function"] if fail else []

    def produce(self, request, progress, cancel_event):
        if self.fail:
            raise engines.EngineError(self.fail)
        self.renders.append(request)
        request.output.write_bytes(b"stand-in render " + request.key.encode("ascii"))

    def output_ok(self, request, path):
        return engines.BaseRunner.output_ok(self, request, path)


class Frames:
    """The frame facts in order (the last one stays)."""

    def __init__(self, *facts):
        self.facts = list(facts) or [{"visible": 0.08, "opaque": 0.0}]
        self.calls = []

    def __call__(self, path, at_seconds):
        self.calls.append((path, at_seconds))
        return self.facts.pop(0) if len(self.facts) > 1 else self.facts[0]


class MakerCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-hf-maker-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        cli = self.root / "hyperframes" / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
        cli.parent.mkdir(parents=True)
        cli.write_text("// stand-in\n", encoding="utf-8")
        (cli.parent.parent / "package.json").write_text('{"version": "0.9.35"}', encoding="utf-8")
        self.folder = self.root / "hyperframes" / maker.PROJECT
        self.runner = StandInRunner(self.root, self.root / "renders")

    def make(self, provider, *, frames=None, runner=None, **kwargs):
        options = {"width": 720, "height": 1280, "fps": 30, "seconds": 2.5}
        options.update(kwargs)
        return maker.make("three steps tick on one by one", "Plan, film, post", provider=provider,
                          folder=self.folder, runner=runner or self.runner, frames_of=frames or Frames(), **options)

    def pages(self):
        return sorted(path.name for path in self.folder.iterdir() if (path / "index.html").is_file()) \
            if self.folder.is_dir() else []


class GoodPageTests(MakerCase):
    def test_a_scripted_page_is_checked_written_rendered_with_hyperframes_and_recorded(self):
        provider = Provider(good_answer())
        result = self.make(provider)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(provider.calls[0]["schema"], maker.SCHEMA)
        self.assertIn("function draw(t, v, k)", provider.calls[0]["system"])
        self.assertIn("THE KIT", provider.calls[0]["prompt"])
        self.assertIn("Plan, film, post", provider.calls[0]["prompt"])
        self.assertEqual(result["engine"], "hyperframes")
        self.assertEqual(result["engine_name"], "hyperframes:vidu-made/StepTicks")
        self.assertEqual(engines.split_engine("remotion", result["engine_name"]), ("hyperframes", "vidu-made/StepTicks"))
        page = (self.folder / "StepTicks" / "index.html").read_text(encoding="utf-8")
        for part in ('data-composition-id="StepTicks"', "data-no-timeline", 'data-width="720"', "hf-seek",
                     "background: transparent", 'url("fonts/NotoSans-Variable.ttf")', "function draw(t, v, k)"):
            self.assertIn(part, page)
        self.assertNotIn("gsap", page.lower())
        # The real engines code finds the page in the collection and reads its settings.
        request = self.runner.renders[0]
        self.assertEqual((request.kind, request.composition.project, request.composition.id),
                         ("hyperframes", "vidu-made", "StepTicks"))
        self.assertEqual(request.props["words"], "Plan|Film|Post")
        self.assertEqual(request.composition.kinds["accent"], "color")
        self.assertEqual(request.frames, 75)
        index = maker.load_index(self.folder)
        self.assertEqual([(item["name"], item["engine"], item["said"]) for item in index["pieces"]],
                         [("StepTicks", "hyperframes", "Plan, film, post")])
        self.assertTrue((self.folder / "fonts" / "NotoSans-Variable.ttf").is_file(), "the house fonts, local")
        # The page passes the engine's own job check (no GSAP) at the sequence size.
        job = self.root / "job"
        job.mkdir()
        text = engines.hyperframes_page(page, request, job)
        self.assertIn('data-width="720"', text)

    def test_a_phones_ratio_rate_makes_the_page(self):
        # 1 Dec 2026: his 59.94 fps video ("60000/1001") got no new animation - float() of the ratio text failed.
        provider = Provider(good_answer())
        result = self.make(provider, fps="60000/1001")
        self.assertIn("59.94", provider.calls[0]["prompt"])
        self.assertEqual(result["engine"], "hyperframes")
        self.assertEqual(self.runner.renders[0].fps, "60000/1001")

    def test_the_job_of_a_collection_page_is_that_page_with_the_shared_fonts(self):
        self.make(Provider(good_answer()))
        self.make(Provider(good_answer(name="DataCard")))
        names = sorted(item.name for item in self.runner.compositions("hyperframes"))
        self.assertEqual(names, ["vidu-made/DataCard", "vidu-made/StepTicks"])
        project, request = self.runner.request("hyperframes", "vidu-made/StepTicks", {"words": "A|B"}, 720, 1280, 30)
        self.assertEqual(project.folder.name, "StepTicks")
        job = self.root / "job"
        self.runner.write_job(project, request, job)
        self.assertIn('data-composition-id="StepTicks"', (job / "index.html").read_text(encoding="utf-8"))
        self.assertTrue((job / "fonts" / "NotoSans-Variable.ttf").is_file())
        self.assertEqual(json.loads((job / "variables.json").read_text(encoding="utf-8"))["words"], "A|B")
        # HyperFrames' browser cache is the engine's own, beside node_modules (never a download per collection).
        self.assertEqual(Path(self.runner.environment(project)["HYPERFRAMES_CACHE_DIR"]),
                         self.root / "hyperframes" / "cache")

    def test_found_again_and_rendered_with_new_words(self):
        self.make(Provider(good_answer()))
        found = maker.find("steps that tick on one by one", self.folder)
        self.assertEqual(found["name"], "StepTicks")
        self.assertIsNone(maker.find("a rocket launch over a city", self.folder))
        self.assertEqual(maker.reuse("three steps tick on one by one", "Plan, film, post", self.folder)["props"], {})
        again = maker.reuse("three steps tick on one by one", "Pray|Read|Give", self.folder)
        self.assertEqual((again["engine_name"], again["props"]),
                         ("hyperframes:vidu-made/StepTicks", {"words": "Pray|Read|Give"}))
        self.assertIsNone(maker.reuse("three steps tick on one by one", "a long sentence of many more than six "
                                      "words is never a card", self.folder))
        made = maker.render_made("StepTicks", {"words": "Pray|Read|Give"}, width=720, height=1280,
                                 folder=self.folder, runner=self.runner)
        self.assertEqual(made["engine_name"], "hyperframes:vidu-made/StepTicks")
        self.assertEqual(self.runner.renders[-1].props["words"], "Pray|Read|Give")
        self.assertEqual(len(maker.load_index(self.folder)["pieces"][0]["renders"]), 2)
        with self.assertRaises(engines.EngineError):
            maker.render_made("StepTicks", {"colour": "#ffffff"}, folder=self.folder, runner=self.runner)


class CorrectionTests(MakerCase):
    def test_a_page_with_gsap_is_refused_and_corrected_once(self):
        gsap = good_answer(js=GOOD_JS + "gsap.to('.card', {x: 100});\n")
        provider = Provider(gsap, good_answer())
        result = self.make(provider)
        self.assertEqual(result["calls"], 2)
        self.assertIn("GSAP", provider.calls[1]["prompt"])
        self.assertIn("GSAP", " ".join(result["notes"]))
        self.assertNotIn("gsap", (self.folder / "StepTicks" / "index.html").read_text(encoding="utf-8").lower())

    def test_gsap_after_the_correction_keeps_nothing(self):
        script = good_answer(html=GOOD_HTML + '<script src="gsap.min.js"></script>')
        with self.assertRaises(maker.MakerError) as caught:
            self.make(Provider(script, script))
        self.assertIn("GSAP", str(caught.exception))
        self.assertEqual(self.pages(), [])
        self.assertEqual(maker.load_index(self.folder)["pieces"], [])
        self.assertEqual(self.runner.renders, [])

    def test_the_engine_refuses_a_page_that_uses_gsap(self):
        self.make(Provider(good_answer()))
        page = self.folder / "StepTicks" / "index.html"
        page.write_text(page.read_text(encoding="utf-8").replace("function draw(t, v, k) {",
                                                                 "function draw(t, v, k) { gsap.set({});"),
                        encoding="utf-8")
        project, request = self.runner.request("hyperframes", "vidu-made/StepTicks", {}, 720, 1280, 30)
        with self.assertRaises(engines.EngineError):
            engines.hyperframes_page(page.read_text(encoding="utf-8"), request, self.root)

    def test_an_empty_render_gets_one_correction_then_is_refused(self):
        provider = Provider(good_answer(), good_answer(why="Now drawn inside the frame."))
        frames = Frames({"visible": 0.0, "opaque": 0.0}, {"visible": 0.0, "opaque": 0.0}, {"visible": 0.0,
                                                                                            "opaque": 0.0},
                        {"visible": 0.05, "opaque": 0.0})
        result = self.make(provider, frames=frames)
        self.assertEqual(result["calls"], 2)
        self.assertIn("the rendered middle frame is empty", provider.calls[1]["prompt"])
        self.assertIn("Its js:", provider.calls[1]["prompt"])
        self.assertEqual(len(self.runner.renders), 2)
        with self.assertRaises(maker.MakerError):
            self.make(Provider(good_answer(name="Other"), good_answer(name="Other")),
                      frames=Frames({"visible": 0.0, "opaque": 0.0}))
        self.assertEqual(self.pages(), ["StepTicks"])

    def test_a_filled_background_is_sent_back_once(self):
        provider = Provider(good_answer(), good_answer())
        result = self.make(provider, frames=Frames(*[{"visible": 1.0, "opaque": 1.0}] * 3,
                                                   {"visible": 0.1, "opaque": 0.02}))
        self.assertEqual(result["calls"], 2)
        self.assertIn("not transparent", provider.calls[1]["prompt"])

    def test_a_render_that_fails_on_the_page_sends_the_log_back_once(self):
        failing = StandInRunner(self.root, self.root / "renders", fail="HyperFrames stopped (exit code 1)")
        provider = Provider(good_answer(), good_answer())
        with self.assertRaises(engines.EngineError):
            self.make(provider, runner=failing)
        self.assertIn("v.words.split is not a function", provider.calls[1]["prompt"])
        self.assertEqual(self.pages(), [])

    def test_a_render_timeout_is_not_sent_back(self):
        failing = StandInRunner(self.root, self.root / "renders",
                                fail="The render took longer than 240 seconds and was stopped.")
        provider = Provider(good_answer())
        with self.assertRaises(engines.EngineError):
            self.make(provider, runner=failing)
        self.assertEqual(len(provider.calls), 1)


class RuleTests(unittest.TestCase):
    def test_the_house_rules_in_the_page_part(self):
        refused = {
            "fetch": good_answer(js=GOOD_JS + "fetch('x');\n"),
            "web address": good_answer(css="div { background: url(https://example.com/a.png); }"),
            "random": good_answer(js=GOOD_JS.replace("const cw", "const r = Math.random();\n  const cw")),
            "keyframes": good_answer(css="@keyframes x { from { opacity: 0; } }"),
            "transition": good_answer(css=".card { transition: opacity 1s; }"),
            "innerHTML": good_answer(js=GOOD_JS + "function setup(v, k) { k.$('.title').innerHTML = v.words; }\n"),
            "window": good_answer(js=GOOD_JS + "window.x = 1;\n"),
            "script tag": good_answer(html=GOOD_HTML + "<script>1</script>"),
            "image": good_answer(html=GOOD_HTML + '<img src="a.png">'),
            "timer": good_answer(js=GOOD_JS + "setTimeout(draw, 10);\n"),
            "clock": good_answer(js=GOOD_JS + "const now = Date.now();\n"),
            "handler": good_answer(html='<div class="card" onclick="x()"></div>'),
            "attributes": good_answer(html='<div data-start="1"></div>'),
            "tiny font": good_answer(css=".title { font-size: 12px; }"),
            "no draw": good_answer(js="function paint(t) {}\n"),
            "font face": good_answer(css='@font-face { font-family: "X"; src: local("Arial"); }'),
        }
        for why, answer in refused.items():
            piece, problems = maker.check_answer(answer)
            self.assertIsNone(piece, why)
            self.assertTrue(problems, why)
        piece, problems = maker.check_answer(good_answer())
        self.assertEqual(problems, [])
        self.assertIn("url(#g)", piece.css + piece.html, "an SVG gradient of its own is fine")
        self.assertEqual(maker.check_answer(maker.EXAMPLE | {"duration_frames": 75})[1], [], "the example obeys")

    def test_settings_are_flat_with_the_required_ones_and_the_name_is_safe(self):
        props = dict(GOOD_PROPS)
        del props["words"]
        self.assertTrue(any("words" in item for item in maker.check_answer(good_answer(props=props))[1]))
        self.assertTrue(maker.check_answer(good_answer(props=dict(GOOD_PROPS, items=["a", "b"])))[1])
        self.assertTrue(maker.check_answer(good_answer(name="step ticks"))[1])
        self.assertTrue(maker.check_answer(good_answer(name="Fonts"))[1])
        piece, _problems = maker.check_answer(good_answer(duration_frames=900), {"StepTicks"}, accent="#e0b04a",
                                              frames=75)
        self.assertEqual((piece.name, piece.props["accent"], piece.frames), ("StepTicks2", "#e0b04a", 112))

    def test_bad_inputs_are_refused_in_words(self):
        for kwargs in ({"seconds": 60}, {"accent": "blue"}, {"fps": 0}):
            with self.assertRaises(maker.MakerError):
                maker.make("steps", "x", provider=Provider(), folder=tempfile.gettempdir(), **kwargs)

    def test_the_page_text_keeps_the_model_s_text_inside_its_tags(self):
        piece = maker.example_piece()
        piece.js += "// </script><script>alert(1)</script>\n"
        page = maker.page_text(piece, width=1080, height=1920, fps=30)
        self.assertEqual(page.lower().count("</script>"), 2, "the model's text cannot close its script")
        self.assertIn("data-composition-variables", page)
        variables = json.loads(engines._attribute(page, "data-composition-variables"))
        self.assertEqual({item["id"]: item["type"] for item in variables}["accent"], "color")


class EnginesTests(unittest.TestCase):
    def test_a_composition_may_name_its_engine_first(self):
        self.assertEqual(engines.split_engine("remotion", "hyperframes:vidu-made/A"), ("hyperframes", "vidu-made/A"))
        self.assertEqual(engines.split_engine("remotion", "vidu-made/A"), ("remotion", "vidu-made/A"))
        self.assertEqual(engines.split_engine("hyperframes", "other:x"), ("hyperframes", "other:x"))

    def test_render_layer_renders_a_made_page_with_hyperframes(self):
        from project import Editor, Project
        folder = Path(tempfile.mkdtemp(prefix="cutroom-hf-layer-"))
        self.addCleanup(shutil.rmtree, folder, True)
        editor = Editor(Project.new("Layer"))
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        runner = engines.FakeRunner(folder)
        with mock.patch.object(editor, "engine_runner", runner, create=True):
            placed = engines.render_engine_layer(editor, "remotion", "hyperframes:lower-third", {"title": "Plan"},
                                                 start_ms=1000)  # Editor.render_engine_layer (engines.attach)
        self.assertEqual(placed["engine"], "hyperframes")
        self.assertEqual(runner.renders[0].kind, "hyperframes")
        self.assertIn("HyperFrames", editor.project.source(next(clip for clip in editor.project.clips
                                                                if clip.id == placed["clip_id"]).source_id).name)


class DesignTests(MakerCase):
    """The design chooses the engine of each new animation; a made page is placed as engine.render_layer."""

    def test_the_design_s_engine_field_is_offered_and_read(self):
        import edit_design
        self.assertNotIn("engine", json.dumps(edit_design.schema()["properties"]["animations"]))
        item = edit_design.schema(makes=True)["properties"]["animations"]["items"]
        self.assertIn("engine", item["required"])
        self.assertEqual(item["properties"]["engine"]["enum"], ["", "hyperframes", "remotion"])
        self.assertIn("\"hyperframes\" (an HTML page", edit_design.MAKE_TEXT)
        base = {"at": "0:04", "words": "Plan, film, post", "kind": edit_design.ANIMATION_KINDS[0], "why": "Steps."}
        design = edit_design.read({"style": "talking_head_motion_short", "animations": [
            dict(base, piece="", make="Three steps tick on.", engine="hyperframes"),
            dict(base, piece="", make="Coins stack up.", engine="remotion"),
            dict(base, piece="", make="A list.", engine="flash"),
            dict(base, piece="", make="", engine="hyperframes")]})
        self.assertEqual([item["engine"] for item in design.animations], ["hyperframes", "remotion", "", ""])
        self.assertIn("a new animation in HyperFrames (Three steps tick on.)", edit_design.plan_text(design))

    def test_a_made_page_is_placed_and_rendered_as_engine_render_layer_hyperframes(self):
        import auto_plan
        import edit_brief
        import edit_compile
        import edit_design
        from tests.test_edit_design import DESIGN, WORDS, talk
        made = self.make(Provider(good_answer()))
        answer = json.loads(json.dumps(DESIGN))
        answer["animations"] = [{"at": "0:12", "words": "He kept his patience every single day.", "kind": "days",
                                 "piece": "", "why": "Patience day after day.", "engine": "hyperframes",
                                 "make": "Three steps tick on one by one."}]
        design = edit_design.read(answer)
        design.animations[0].update(made=made["engine_name"], engine="hyperframes", props={"words": "Day|By|Day"})
        reading = edit_brief.parse_instruction(WORDS)
        editor = talk()
        brief = edit_brief.build_brief(editor.project, reading)
        project = auto_plan.plan_base(editor.project, "polish")
        edit_design.apply(reading, design)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        planned = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                            instruction=reading, design=design)
        steps = [step for step in planned.steps if step.cmd == "engine.render_layer"]
        self.assertEqual((steps[0].args["engine"], steps[0].args["composition"]),
                         ("hyperframes", "vidu-made/StepTicks"))
        self.assertEqual(len(steps), 1, [step.cmd for step in planned.steps])
        engine, composition = engines.split_engine(steps[0].args["engine"], steps[0].args["composition"])
        self.assertEqual((engine, composition), ("hyperframes", "vidu-made/StepTicks"))
        with mock.patch.object(editor, "engine_runner", self.runner, create=True):
            placed = engines.render_engine_layer(editor, **steps[0].args)
        self.assertEqual(placed["engine"], "hyperframes")
        self.assertEqual(self.runner.renders[-1].props["words"], "Day|By|Day")
        self.assertEqual((self.runner.renders[-1].width, self.runner.renders[-1].height), (1080, 1920))
        clip = next(item for item in editor.project.clips if item.id == placed["clip_id"])
        self.assertEqual(clip.start_ms, steps[0].args["start_ms"])
        self.assertIn("Motion (HyperFrames): StepTicks", editor.project.source(clip.source_id).name)


class RuntimeTests(unittest.TestCase):
    """agent_runtime._make_animations builds each new animation with the engine the design chose."""

    def design(self, *engines_chosen):
        import edit_design
        answer = {"style": "talking_head_motion_short", "animations": [
            {"at": f"0:0{number}", "words": "Plan, film, post", "kind": "list", "piece": "", "why": "The steps.",
             "make": f"Three steps tick on one by one ({number}).", "engine": engine}
            for number, engine in enumerate(engines_chosen, 1)]}
        import preset_registry
        if "list" not in edit_design.ANIMATION_KINDS:
            for item in answer["animations"]:
                item["kind"] = next(iter(preset_registry.KINDS))
        return edit_design.read(answer)

    def run_runtime(self, design, *, remotion=True, hyper=True, reuse=None):
        import agent_runtime
        from project import Editor, Project
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        made_hf = {"engine_name": "hyperframes:vidu-made/StepTicks", "props": {"words": "Plan|Film|Post"}}
        made_rm = {"engine_name": "vidu-made/StepStack", "props": {"title": "Plan"}}
        missing = animation_maker.MakerError("not installed")
        with mock.patch.object(animation_maker, "default_folder",
                               **({"return_value": Path("rm")} if remotion else {"side_effect": missing})), \
                mock.patch.object(maker, "default_folder",
                                  **({"return_value": Path("hf")} if hyper else {"side_effect": missing})), \
                mock.patch.object(maker, "reuse", return_value=reuse), \
                mock.patch.object(maker, "make", return_value=made_hf) as hf_make, \
                mock.patch.object(animation_maker, "make", return_value=made_rm) as rm_make:
            agent_runtime._make_animations(design, mock.Mock(id="claude_cli"), editor.project)
        return hf_make, rm_make

    def test_the_design_s_engine_chooses_the_maker(self):
        design = self.design("hyperframes", "remotion")
        hf_make, rm_make = self.run_runtime(design)
        self.assertEqual(hf_make.call_count, 1)
        self.assertEqual(hf_make.call_args.args[:2], ("Three steps tick on one by one (1).", "Plan, film, post"))
        self.assertEqual(hf_make.call_args.kwargs["folder"], Path("hf"))
        self.assertEqual(rm_make.call_args.kwargs["folder"], Path("rm"))
        self.assertEqual([(item["made"], item["engine"]) for item in design.animations],
                         [("hyperframes:vidu-made/StepTicks", "hyperframes"), ("vidu-made/StepStack", "remotion")])
        self.assertEqual(design.animations[0]["props"], {"words": "Plan|Film|Post"})

    def test_an_engine_that_is_not_installed_falls_back_to_the_other(self):
        design = self.design("hyperframes", "")
        hf_make, rm_make = self.run_runtime(design, hyper=False)
        self.assertEqual((hf_make.call_count, rm_make.call_count), (0, 2))
        design = self.design("remotion")
        hf_make, rm_make = self.run_runtime(design, remotion=False)
        self.assertEqual((hf_make.call_count, rm_make.call_count), (1, 0))
        self.assertEqual(design.animations[0]["engine"], "hyperframes")

    def test_a_page_made_before_is_used_again_without_asking_claude(self):
        design = self.design("hyperframes")
        again = {"engine_name": "hyperframes:vidu-made/StepTicks", "props": {}, "composition": "StepTicks",
                 "score": 0.9}
        hf_make, _rm_make = self.run_runtime(design, reuse=again)
        self.assertEqual(hf_make.call_count, 0)
        self.assertEqual((design.animations[0]["made"], design.animations[0]["props"]),
                         ("hyperframes:vidu-made/StepTicks", {}))


@unittest.skipUnless(os.environ.get("CUTROOM_REAL_HYPERFRAMES") == "1",
                     "Set CUTROOM_REAL_HYPERFRAMES=1 to render the house example with the real HyperFrames.")
class RealRenderTests(unittest.TestCase):
    """One real render of a scripted page through the installed HyperFrames (CUTROOM_ENGINES or engines.json)."""

    def test_the_house_example_renders_and_shows_something(self):
        collection = maker.default_folder().parent / f"test-{os.getpid()}"
        self.addCleanup(shutil.rmtree, collection, True)
        answer = dict(maker.EXAMPLE, duration_frames=60, why="The house example.")
        result = maker.make("a checklist", "Plan the video", provider=Provider(answer), folder=collection,
                            width=540, height=960, seconds=2.0)
        self.assertTrue(Path(result["path"]).is_file())
        self.assertGreater(min(result["frames"][1:]), animation_maker.VISIBLE_SHARE)


if __name__ == "__main__":
    unittest.main()
