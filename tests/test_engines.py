"""engines: Remotion and HyperFrames called as outside programs (X5, R20). Tests never run Node: the engine folders
are written here, and the engine's command-line script is a small Python stand-in (run by this Python in place of
node), so the real runner's command lines, environment, job folders, progress, retry, time cap, cancel, output
check and cache are all exercised. The command (engine.render_layer) runs on engines.FakeRunner.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog  # noqa: E402
import command_layer  # noqa: E402
import engines  # noqa: E402
from project import Editor, clone_data  # noqa: E402

command_catalog.install_commands()

ROOT_TSX = """import { Composition } from "remotion";
import { LowerThird, LowerThirdProps } from "./LowerThird";

const defaults: LowerThirdProps = {
  title: "Haider Ali",
  subtitle: 'It\\'s "Cutroom"',
  accent: "#ff7a1a",
  opaqueBackground: false,
  size: 84,
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition id="LowerThird" component={LowerThird} durationInFrames={90} fps={30}
        width={1920} height={1080} defaultProps={defaults} />
      <Composition id="Card" component={Card} durationInFrames={60} fps={25} width={1080} height={1920}
        defaultProps={{ heading: "Bayan", fontFamily: "Segoe UI", fontFile: "" }} />
    </>
  );
};
"""

HF_PAGE = """<!doctype html>
<html lang="en" data-composition-variables='[
    {"id":"title","type":"string","label":"Title","default":"Haider Ali"},
    {"id":"accent","type":"color","label":"Accent","default":"#ff7a1a"}]'>
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=1920, height=1080" />
    <!-- GSAP-free: plain CSS keyframes. -->
    <style> .title { font-family: Arial; } </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-no-timeline data-start="0" data-duration="2" data-width="1920"
         data-height="1080">
      <div class="title" data-var-text="title">Haider Ali</div>
    </div>
  </body>
</html>
"""

# The engine's command-line script, played by Python: it records what it was given, prints progress like the
# engine and writes the output file. FAKE_ENGINE_MODE: ok, transient-once, fail, sleep.
FAKE_CLI = r'''
import json, os, sys, time
args = sys.argv[1:]
mode = os.environ.get("FAKE_ENGINE_MODE", "ok")
record = os.environ["FAKE_ENGINE_RECORD"]
if "--output" in args:
    out, job = args[args.index("--output") + 1], args[1]
else:
    out, job = args[3], os.path.dirname(args[4].split("=", 1)[1])
entry = {"args": args, "cwd": os.getcwd(), "files": sorted(os.listdir(job)),
         "env": {key: os.environ.get(key) for key in ("HYPERFRAMES_NO_TELEMETRY", "DO_NOT_TRACK",
                 "REMOTION_LICENSE_KEY", "HYPERFRAMES_CACHE_DIR", "npm_config_ignore_scripts")}}
for name in ("props.json", "variables.json", "index.html"):
    path = os.path.join(job, name)
    if os.path.isfile(path):
        entry[name] = open(path, encoding="utf-8").read()
with open(record, "a", encoding="utf-8") as handle:
    handle.write(json.dumps(entry) + "\n")
if mode == "transient-once" and not os.path.exists(record + ".once"):
    open(record + ".once", "w").close()
    print("x264 [error]: malloc of size 7088704 failed", flush=True)
    sys.exit(1)
if mode == "slow-once" and not os.path.exists(record + ".once"):
    open(record + ".once", "w").close()
    time.sleep(60)
if mode == "fail":
    print("Bundling 100%", flush=True)
    print("Error: the composition threw an error", flush=True)
    sys.exit(3)
for number in (1, 45, 90):
    print(f"Rendered {number}/90, time remaining: 1s", flush=True)
    if mode == "sleep":
        time.sleep(60)
with open(out, "wb") as handle:
    handle.write(b"a stand-in ProRes file")
print("Encoded 90/90", flush=True)
'''


def good_probe(width=1080, height=1920, frames=90):
    return lambda _path: {"codec": "prores", "pix_fmt": "yuva444p12le", "width": width, "height": height,
                          "frames": frames}


class EngineFolder:
    """A temporary engines folder: remotion/lower-third and hyperframes/lower-third, their CLIs the stand-in."""

    def __init__(self, root: Path):
        self.root = root
        remotion = root / "remotion" / "lower-third"
        (remotion / "src").mkdir(parents=True)
        (remotion / "src" / "index.ts").write_text("registerRoot(RemotionRoot);\n", encoding="utf-8")
        (remotion / "src" / "Root.tsx").write_text(ROOT_TSX, encoding="utf-8")
        cli = remotion / "node_modules" / "@remotion" / "cli" / "remotion-cli.js"
        cli.parent.mkdir(parents=True)
        cli.write_text(FAKE_CLI, encoding="utf-8")
        (remotion / "node_modules" / "remotion").mkdir(parents=True)
        (remotion / "node_modules" / "remotion" / "package.json").write_text('{"version": "4.0.543"}')
        hyper = root / "hyperframes"
        page = hyper / "lower-third" / "index.html"
        page.parent.mkdir(parents=True)
        page.write_text(HF_PAGE, encoding="utf-8")
        (hyper / "lower-third" / "out").mkdir()
        (hyper / "lower-third" / "out" / "old.mov").write_bytes(b"old")
        hf_cli = hyper / "node_modules" / "hyperframes" / "bin" / "hyperframes.mjs"
        hf_cli.parent.mkdir(parents=True)
        hf_cli.write_text(FAKE_CLI, encoding="utf-8")
        (hyper / "node_modules" / "hyperframes" / "package.json").write_text('{"version": "0.9.35"}')
        self.remotion, self.hyper = remotion, hyper


class TempCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-engines-test-"))
        self.addCleanup(shutil.rmtree, self.folder, True)


class FindingTests(TempCase):
    def test_settings_environment_and_home_are_searched_in_order_once(self):
        data = self.folder / "data"
        engines.save_settings(data, [str(self.folder / "mine")], node="")
        environ = {"CUTROOM_ENGINES": os.pathsep.join([str(self.folder / "env"), str(self.folder / "mine")]),
                   "USERPROFILE": str(self.folder / "home")}
        self.assertEqual(engines.default_folders(data, environ),
                         [self.folder / "mine", self.folder / "env", self.folder / "home" / "CutroomEngines"])
        self.assertEqual(engines.default_folders(None, {"USERPROFILE": str(self.folder)}),
                         [self.folder / "CutroomEngines"])
        (data / "engines.json").write_text("not json", encoding="utf-8")
        self.assertEqual(engines.load_settings(data), {"folders": [], "node": ""})

    def test_node_from_the_setting_then_program_files(self):
        node = self.folder / "Programs" / "nodejs" / "node.exe"
        node.parent.mkdir(parents=True)
        node.write_bytes(b"")
        self.assertEqual(engines.find_node(str(node), {"PATH": ""}), str(node))
        self.assertEqual(engines.find_node("", {"PATH": str(self.folder / "empty"),
                                                "ProgramFiles": str(self.folder / "Programs")}), str(node))
        self.assertIsNone(engines.find_node("", {"PATH": str(self.folder / "empty")}))

    def test_projects_and_their_compositions_are_read_without_node(self):
        EngineFolder(self.folder)
        projects = engines.find_projects([self.folder, self.folder / "missing"])
        self.assertEqual([(item.kind, item.name, item.version) for item in projects],
                         [("remotion", "lower-third", "4.0.543"), ("hyperframes", "lower-third", "0.9.35")])
        lower, card = engines.scan(projects[0])
        self.assertEqual((lower.id, lower.width, lower.height, lower.fps, lower.frames), ("LowerThird", 1920, 1080,
                                                                                          30.0, 90))
        self.assertEqual(lower.props, {"title": "Haider Ali", "subtitle": 'It\'s "Cutroom"', "accent": "#ff7a1a",
                                       "opaqueBackground": False, "size": 84})
        self.assertEqual(lower.kinds, {"title": "text", "subtitle": "text", "accent": "color",
                                       "opaqueBackground": "bool", "size": "number"})
        self.assertEqual((card.id, card.fps, card.seconds), ("Card", 25.0, 2.4))
        self.assertEqual(card.kinds, {"heading": "text", "fontFamily": "font", "fontFile": "font_file"})
        (page,) = engines.scan(projects[1])
        self.assertEqual((page.id, page.width, page.height, page.frames), ("lower-third", 1920, 1080, 60))
        self.assertEqual((page.props, page.kinds), ({"title": "Haider Ali", "accent": "#ff7a1a"},
                                                     {"title": "text", "accent": "color"}))


class RequestTests(TempCase):
    def setUp(self):
        super().setUp()
        EngineFolder(self.folder)
        self.runner = engines.EngineRunner([self.folder], node=sys.executable, output_dir=self.folder / "out",
                                           probe=good_probe())

    def test_settings_are_checked_in_plain_words(self):
        for props, words in (({"name": "x"}, "LowerThird has no setting name. Its settings: title"),
                             ({"accent": "green"}, "accent is a colour"),
                             ({"opaqueBackground": "yes"}, "true or false"),
                             ({"size": True}, "a number"),
                             ({"title": "x" * 501}, "too long"),
                             ({"title": "a\x07b"}, "control character"),
                             ("title", "named values")):
            with self.subTest(props=props), self.assertRaisesRegex(engines.EngineError, words):
                self.runner.request("remotion", "LowerThird", props, 1080, 1920, 30)
        with self.assertRaisesRegex(engines.EngineError, "no composition \"Nope\". Its compositions: lower-third/"):
            self.runner.request("remotion", "Nope", {}, 1080, 1920, 30)
        with self.assertRaisesRegex(engines.EngineError, "engine is one of"):
            self.runner.request("blender", "LowerThird", {}, 1080, 1920, 30)
        with self.assertRaisesRegex(engines.EngineError, "Choose one of Cutroom's fonts"):
            self.runner.request("remotion", "LowerThird", {}, 1080, 1920, 30, font="Comic Sans")

    def test_urdu_words_get_the_nastaliq_font_and_a_chosen_font_is_for_every_text(self):
        _project, request = self.runner.request("remotion", "LowerThird", {"title": "ساتھ ناشتہ"}, 1080, 1920, 30)
        self.assertEqual((request.font, request.font_props), ("Noto Nastaliq Urdu", ["title"]))
        _project, request = self.runner.request("remotion", "LowerThird", {"title": "Breakfast"}, 1080, 1920, 30)
        self.assertEqual((request.font, request.font_props), ("", []))
        _project, request = self.runner.request("remotion", "LowerThird", {}, 1080, 1920, 30, font="Gulzar")
        self.assertEqual((request.font, request.font_props), ("Gulzar", ["title", "subtitle"]))

    def test_the_key_follows_every_input_and_the_length_follows_the_rate(self):
        first = self.runner.request("remotion", "LowerThird", {"title": "A"}, 1080, 1920, 30)[1]
        self.assertEqual(self.runner.request("remotion", "LowerThird", {"title": "A"}, 1080, 1920, 30)[1].key,
                         first.key)
        for props, width, fps in (({"title": "B"}, 1080, 30), ({"title": "A"}, 1920, 30),
                                  ({"title": "A"}, 1080, "30000/1001")):
            with self.subTest(props=props, width=width, fps=fps):
                self.assertNotEqual(self.runner.request("remotion", "LowerThird", props, width, 1920, fps)[1].key,
                                    first.key)
        ntsc = self.runner.request("remotion", "LowerThird", {}, 1080, 1920, "30000/1001")[1]
        self.assertEqual((ntsc.fps, ntsc.frames, ntsc.duration_ms), ("30000/1001", 90, 3003))
        pal = self.runner.request("remotion", "LowerThird", {}, 1080, 1920, 25)[1]
        self.assertEqual((pal.frames, pal.duration_ms), (75, 3000), "3 s stay 3 s at another rate")
        self.assertEqual(first.output.parent, self.folder / "out")
        self.assertRegex(first.output.name, r"^LowerThird-[0-9a-f]{16}\.mov$")

    def test_progress_lines(self):
        cases = [("Bundling 50%", "remotion", 0.05), ("Rendered 45/90, time remaining: 3s", "remotion", 0.5),
                 ("\x1b[90mEncoded 90/90\x1b[39m", "remotion", 1.0),
                 ("  ████░░  51%  Streaming frame 42/90", "hyperframes", 0.51), ("frame 30/60", "hyperframes", 0.5),
                 ("Getting composition", "remotion", None)]
        for line, kind, expected in cases:
            with self.subTest(line=line):
                found = engines.parse_progress(line, kind)
                if expected is None:
                    self.assertIsNone(found)
                else:
                    self.assertAlmostEqual(found, expected, places=3)


class HyperFramesPageTests(TempCase):
    def request(self, props, font=""):
        runner = engines.FakeRunner(self.folder)
        return runner.request("hyperframes", "lower-third", props, 1080, 2048, 30, font)[1]

    def test_size_font_and_right_to_left(self):
        request = self.request({"title": "ساتھ ناشتہ"})
        page = engines.hyperframes_page(HF_PAGE, request, self.folder)
        self.assertIn('data-width="1080"', page)
        self.assertIn('data-height="2048"', page)
        self.assertIn('content="width=1080, height=2048"', page)
        self.assertIn('@font-face { font-family: "Cutroom Noto Nastaliq Urdu"; src: url("cutroom-fonts/', page)
        self.assertIn('[data-var-text="title"] { font-family: "Cutroom Noto Nastaliq Urdu", sans-serif !important; '
                      'unicode-bidi: plaintext;', page)
        self.assertNotIn('[data-var-text="subtitle"]', page, "English words keep the composition's font")
        self.assertEqual([path.suffix for path in (self.folder / "cutroom-fonts").iterdir()], [".ttf"])
        self.assertLess(page.index("Cutroom job settings"), page.index("</head>"))

    def test_a_page_that_uses_gsap_is_refused_and_a_comment_is_not(self):
        request = self.request({})
        engines.hyperframes_page(HF_PAGE, request, self.folder)  # "GSAP-free" in a comment is fine.
        for script in ('<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>',
                       "<script>window.gsap.to('.title', {x: 100});</script>"):
            with self.subTest(script=script), self.assertRaisesRegex(engines.EngineError, "uses GSAP"):
                engines.hyperframes_page(HF_PAGE.replace("</head>", script + "</head>"), request, self.folder)


class RealRunnerTests(TempCase):
    """EngineRunner with the stand-in CLI run by this Python (no Node)."""

    def setUp(self):
        super().setUp()
        self.engine = EngineFolder(self.folder / "engines")
        self.record = self.folder / "record.jsonl"
        patcher = mock.patch.dict(os.environ, {"FAKE_ENGINE_RECORD": str(self.record), "FAKE_ENGINE_MODE": "ok",
                                               "REMOTION_LICENSE_KEY": "free-license"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.out = self.folder / "renders"

    def runner(self, probe=None, **extra):
        return engines.EngineRunner([self.folder / "engines"], node=sys.executable, output_dir=self.out,
                                    probe=probe or good_probe(), **extra)

    def runs(self) -> list[dict]:
        if not self.record.is_file():
            return []
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def test_a_remotion_render_command_progress_check_and_cache(self):
        runner = self.runner()
        project, request = runner.request("remotion", "LowerThird", {"title": "ساتھ ناشتہ", "accent": "#1e9e6a"},
                                          1080, 1920, 30)
        seen = []
        result = runner.render(request, project, progress=lambda fraction, text: seen.append(fraction))
        (run,) = self.runs()
        args = run["args"]
        self.assertEqual(args[:4], ["render", str(project.entry), "LowerThird",
                                    str(request.output.with_name(request.output.stem + ".part.mov"))])
        for flag in ("--codec=prores", "--prores-profile=4444", "--pixel-format=yuva444p10le", "--width=1080",
                     "--height=1920", "--fps=30", "--duration=90", "--concurrency=1"):
            self.assertIn(flag, args)
        self.assertFalse([item for item in args if "license" in item.lower()], "never a licence key (telemetry)")
        self.assertIsNone(run["env"]["REMOTION_LICENSE_KEY"])
        self.assertEqual(run["env"]["DO_NOT_TRACK"], "1")
        self.assertEqual(Path(run["cwd"]), project.folder)
        self.assertEqual(json.loads(run["props.json"]), {"title": "ساتھ ناشتہ", "subtitle": 'It\'s "Cutroom"',
                                                          "accent": "#1e9e6a", "opaqueBackground": False,
                                                          "size": 84})
        self.assertEqual(Path(result["path"]), request.output)
        self.assertEqual(request.output.read_bytes(), b"a stand-in ProRes file")
        self.assertEqual((result["cached"], result["width"], result["height"], result["frames"],
                          result["duration_ms"], result["version"]), (False, 1080, 1920, 90, 3000, "4.0.543"))
        self.assertIn("has no font setting", result["notes"][0])
        self.assertEqual(seen[-1], 1.0)
        self.assertEqual([round(value, 3) for value in seen], [0.109, 0.5, 0.9, 0.99, 1.0],
                         "Rendered 1, 45, 90 of 90; Encoded 90/90 (held below 1 until checked); done")
        self.assertEqual(sorted(path.name for path in self.out.iterdir()), [request.output.name],
                         "no part file and no job folder left")
        again = runner.render(runner.request("remotion", "LowerThird", {"title": "ساتھ ناشتہ", "accent": "#1e9e6a"},
                                             1080, 1920, 30)[1], project)
        self.assertTrue(again["cached"])
        self.assertEqual(len(self.runs()), 1, "the same request reuses the file")

    def test_a_hyperframes_render_uses_a_job_copy(self):
        runner = self.runner(probe=good_probe(1080, 2048, 60))
        project, request = runner.request("hyperframes", "lower-third", {"title": "ساتھ ناشتہ"}, 1080, 2048, 30)
        runner.render(request, project)
        (run,) = self.runs()
        args = run["args"]
        job = Path(args[1])
        self.assertEqual(args[0], "render")
        self.assertNotEqual(job, project.folder, "the owner's composition is never changed")
        for pair in (["--format", "mov"], ["--fps", "30"], ["--workers", "1"]):
            self.assertIn(pair[0], args)
            self.assertEqual(args[args.index(pair[0]) + 1], pair[1])
        self.assertIn("--no-browser-gpu", args)
        self.assertEqual(json.loads(run["variables.json"]), {"title": "ساتھ ناشتہ", "accent": "#ff7a1a"})
        self.assertIn('data-width="1080"', run["index.html"])
        self.assertIn("unicode-bidi: plaintext", run["index.html"])
        self.assertEqual(run["files"], ["cutroom-fonts", "index.html", "variables.json"], "out/ is not copied")
        self.assertEqual(run["env"]["HYPERFRAMES_NO_TELEMETRY"], "1")
        self.assertEqual(Path(run["env"]["HYPERFRAMES_CACHE_DIR"]), self.engine.hyper / "cache")
        self.assertEqual((project.folder / "index.html").read_text(encoding="utf-8"), HF_PAGE)
        self.assertFalse(job.exists(), "the job folder is removed")

    def test_a_transient_failure_is_retried_once(self):
        with mock.patch.dict(os.environ, {"FAKE_ENGINE_MODE": "transient-once"}), \
                mock.patch.object(engines, "RETRY_WAIT_S", 0.0):
            runner = self.runner()
            project, request = runner.request("remotion", "LowerThird", {}, 1080, 1920, 30)
            self.assertFalse(runner.render(request, project)["cached"])
        self.assertEqual(len(self.runs()), 2)

    def test_a_failure_says_what_the_engine_said(self):
        with mock.patch.dict(os.environ, {"FAKE_ENGINE_MODE": "fail"}):
            runner = self.runner()
            project, request = runner.request("remotion", "LowerThird", {}, 1080, 1920, 30)
            with self.assertRaisesRegex(engines.EngineError, r"Remotion stopped \(exit code 3\): .*the composition "
                                                             "threw an error"):
                runner.render(request, project)
        self.assertEqual(len(self.runs()), 1, "not a transient failure: no retry")
        self.assertFalse(request.output.exists())

    def test_a_render_without_alpha_or_with_the_wrong_size_is_not_kept(self):
        for facts, words in (({"pix_fmt": "yuv422p10le"}, "no alpha"), ({"width": 1920}, "1920x1920, not 1080x1920"),
                             ({"frames": 80}, "80 frames, not 90"), ({"codec": "h264"}, "h264, not ProRes")):
            with self.subTest(facts=facts):
                probe = {**good_probe()(None), **facts}
                runner = self.runner(probe=lambda _path, probe=probe: probe)
                project, request = runner.request("remotion", "LowerThird", {"title": str(facts)}, 1080, 1920, 30)
                with self.assertRaisesRegex(engines.EngineError, words):
                    runner.render(request, project)
                self.assertFalse(request.output.exists())

    def test_the_time_cap_and_cancel_end_the_engine(self):
        with mock.patch.dict(os.environ, {"FAKE_ENGINE_MODE": "sleep"}):
            runner = self.runner(timeout_s=1.5)
            project, request = runner.request("remotion", "LowerThird", {}, 1080, 1920, 30)
            started = time.monotonic()
            with self.assertRaisesRegex(engines.EngineError, "longer than 1.5 seconds, and 3 seconds on a second try"):
                runner.render(request, project)
            self.assertLess(time.monotonic() - started, 20)
            self.assertEqual(len(self.runs()), 2, "once more with double the time, then stopped")
            cancel = threading.Event()
            runner = self.runner()
            started = time.monotonic()
            with self.assertRaises(engines.Cancelled):
                runner.render(request, project, progress=lambda _fraction, _text: cancel.set(), cancel_event=cancel)
            self.assertLess(time.monotonic() - started, 20)
        self.assertFalse(request.output.exists())
        self.assertEqual(sorted(path.name for path in self.out.iterdir()), [], "no part file, no job folder")

    def test_a_render_slowed_by_a_busy_pc_gets_a_second_try_with_more_time(self):
        # Proof run 6 (4 Dec 2026): both of the design's animations stopped at their 120 s cap while the PC was busy,
        # and the edit lost its best pieces. The second try has double the time.
        with mock.patch.dict(os.environ, {"FAKE_ENGINE_MODE": "slow-once"}):
            runner = self.runner(timeout_s=1.5)
            project, request = runner.request("remotion", "LowerThird", {}, 1080, 1920, 30)
            runner.render(request, project)
        self.assertTrue(request.output.is_file())
        self.assertEqual(len(self.runs()), 2)

    def test_no_engine_and_no_node_are_said_plainly(self):
        empty = engines.EngineRunner([self.folder / "nothing"], node=sys.executable)
        with self.assertRaisesRegex(engines.EngineError, "Remotion was not found. No motion graphics engine"):
            empty.request("remotion", "LowerThird", {}, 1080, 1920, 30)
        runner = engines.EngineRunner([self.folder / "engines"], node=None, output_dir=self.out)
        project, request = runner.request("remotion", "LowerThird", {}, 1080, 1920, 30)
        with mock.patch.object(engines, "find_node", return_value=None), \
                self.assertRaisesRegex(engines.EngineError, "Node.js was not found"):
            runner.render(request, project)


class CommandTests(TempCase):
    def editor(self, **runner):
        from command_fixtures import basic
        editor, refs = basic()
        editor.engine_runner = engines.FakeRunner(self.folder, **runner)
        return editor, refs

    def test_one_undo_places_the_render_on_a_new_top_track(self):
        editor, _refs = self.editor()
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        before = clone_data(editor.project)
        result = command_layer.run(editor, "engine.render_layer",
                                   {"engine": "remotion", "composition": "LowerThird", "start_ms": 2000,
                                    "props": {"title": "ساتھ ناشتہ", "subtitle": "Breakfast together"}})
        project = editor.project
        source, clip = project.source(result["source_id"]), project.clip(result["clip_id"])
        track = next(item for item in project.tracks if item.id == result["track_id"])
        videos = [item.id for item in project.tracks if item.kind == "Video"]
        self.assertEqual((track.name, track.kind, videos[-1]), ("Motion graphics", "Video", track.id))
        self.assertEqual((source.media_type, source.has_video, source.has_audio, source.width, source.height,
                          source.fps, source.duration_ms), ("Video", True, False, 1080, 1920, 30.0, 3000))
        self.assertEqual((clip.start_ms, clip.in_ms, clip.duration_ms, clip.sound), (2000, 0, 3000, False))
        self.assertIn("ساتھ ناشتہ", source.name)
        self.assertEqual((result["font"], result["seconds"], result["cached"]), ("Noto Nastaliq Urdu", 3.0, False))
        self.assertTrue(Path(result["path"]).is_file())
        second = editor.render_engine_layer("hyperframes", "lower-third", {"title": "Bayan"}, start_ms=0)
        names = [item.name for item in editor.project.tracks if item.kind == "Video"]
        self.assertEqual(names[-2:], ["Motion graphics", "Motion graphics 2"])
        self.assertNotEqual(second["path"], result["path"])
        editor.undo()
        editor.undo()
        self.assertEqual(editor.project, before, "each render is one undo step")

    def test_a_grown_render_is_made_larger_around_its_own_place(self):
        # Proof run 7 (4 Dec 2026): the clients piece's words were 17-26 px; Claude's review removed it twice.
        editor, _refs = self.editor()
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        placed = engines.Composition("remotion", "rows", "Rows", 1080, 1920, 30.0, 90, {"title": "A", "x": 0.5, "y": 0.5},
                             {"title": "text", "x": "number", "y": "number"}, "fake")
        with mock.patch.object(engines.FakeRunner, "COMPOSITIONS", (placed,)):
            made = command_layer.run(editor, "engine.render_layer",
                                     {"engine": "remotion", "composition": "Rows", "start_ms": 0, "grow": 1.33,
                                      "props": {"title": "Clients", "x": 0.506, "y": 0.76}})
            plain = editor.render_engine_layer("remotion", "Rows", {"title": "Clients"}, start_ms=0)
            for bad in (0.5, 2.5, True):
                with self.subTest(grow=bad), self.assertRaisesRegex(ValueError, "grow"):
                    editor.render_engine_layer("remotion", "Rows", {"title": "B"}, start_ms=0, grow=bad)
        larger = [effect for effect in editor.project.clip(made["clip_id"]).effects if effect.kind == "transform"]
        self.assertEqual(len(larger), 1)
        self.assertEqual({key: larger[0].params[key] for key in ("scale", "anchor_x", "anchor_y", "x", "y")},
                         {"scale": 1.33, "anchor_x": 0.506, "anchor_y": 0.76, "x": 0.0, "y": 0.0},
                         "larger around the piece's own place: it stays where it was put")
        self.assertEqual(editor.project.clip(plain["clip_id"]).effects, [], "no grow: the render as it is")

    def test_the_same_request_places_the_same_file_again(self):
        editor, _refs = self.editor()
        first = editor.render_engine_layer("remotion", "LowerThird", {"title": "A"}, start_ms=0)
        second = editor.render_engine_layer("remotion", "LowerThird", {"title": "A"}, start_ms=5000)
        self.assertEqual((second["cached"], second["source_id"]), (True, first["source_id"]))
        self.assertEqual(len(editor.engine_runner.renders), 1)

    def test_a_refused_or_failed_render_changes_nothing(self):
        editor, _refs = self.editor(fail="Remotion stopped (exit code 1): out of memory")
        before, steps = clone_data(editor.project), editor.history()
        for args, words in (({"composition": "LowerThird"}, "out of memory"),
                            ({"composition": "Nope"}, "no composition"),
                            ({"composition": "LowerThird", "props": {"colour": "red"}}, "no setting colour"),
                            ({"composition": ""}, "Name the composition"),
                            ({"composition": "LowerThird", "start_ms": -5}, "start_ms")):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, words):
                editor.render_engine_layer(**args)
        self.assertEqual(editor.project, before)
        self.assertEqual(editor.history(), steps, "no undo step")
        cancel = threading.Event()
        cancel.set()
        editor.engine_runner = engines.FakeRunner(self.folder)
        editor.engine_cancel = cancel
        with self.assertRaises(engines.Cancelled):
            editor.render_engine_layer("remotion", "LowerThird")
        self.assertEqual(editor.project, before)

    def test_a_render_behind_the_speaker_gets_the_speaker_s_cut_out_above_it_in_one_undo(self):
        # The owner's approved IMG_7188 edit like b1v03 (16 Nov 2026) kept his head in front of the cards; the first
        # natural edits put the Remotion cards on his turban and forehead (17 Nov 2026).
        import command_fixtures
        import text_behind
        editor, refs = self.editor()
        record = command_fixtures.resolve("@mask_record", editor, refs)
        steps = len(editor.history()[0])
        before = clone_data(editor.project)
        made = editor.render_engine_layer("remotion", "LowerThird", {"title": "A"}, start_ms=1000,
                                          behind_speaker=True, record=record)
        project = editor.project
        cutout = project.clip(made["cutout_clip_id"])
        render = project.clip(made["clip_id"])
        order = [track.id for track in project.tracks if track.kind == "Video"]
        self.assertEqual(order.index(cutout.track_id), order.index(render.track_id) + 1, "right above the render")
        speaker_track = project.clip(refs["v1a"]).track_id
        title_track = project.clip(refs["title"]).track_id
        self.assertEqual(order.index(render.track_id), order.index(speaker_track) + 1, "right above his picture")
        self.assertLess(order.index(cutout.track_id), order.index(title_track),
                        "the titles and captions stay on top of his cut-out")
        self.assertEqual(project.track(cutout.track_id).name, text_behind.TRACK_NAME)
        self.assertEqual(cutout.source_id, project.clip(refs["v1a"]).source_id, "the speaker, not another render")
        self.assertEqual((cutout.start_ms, cutout.subject_mask), (1000, record))
        self.assertEqual(len(editor.history()[0]), steps + 1, "one undo step")
        editor.undo()
        self.assertEqual(editor.project, before)
        second = editor.render_engine_layer("remotion", "LowerThird", {"title": "B"}, start_ms=1000)
        third = editor.render_engine_layer("remotion", "LowerThird", {"title": "C"}, start_ms=1000,
                                           behind_speaker=True, record=record)
        self.assertNotIn("cutout_clip_id", second)
        self.assertEqual(editor.project.clip(third["cutout_clip_id"]).source_id,
                         editor.project.clip(refs["v1a"]).source_id, "a render below is never taken for the speaker")
        no_speaker, _refs = self.editor()
        no_speaker.project.clips[:] = [clip for clip in no_speaker.project.clips
                                       if no_speaker.project.source(clip.source_id).media_type != "Video"]
        alone = no_speaker.render_engine_layer("remotion", "LowerThird", {"title": "D"}, start_ms=0,
                                               behind_speaker=True, record=record)
        self.assertNotIn("cutout_clip_id", alone, "no speaker under it: the piece stays, in front")
        self.assertTrue(alone["clip_id"])

    def test_a_private_copy_uses_the_window_s_engines_and_render_folder(self):
        # Vidu checks its plan on private copies (Editor(project)) that have no engine settings of their own; on
        # 17 Nov 2026 every b1v03 piece failed there with "Remotion was not found" while the window had Remotion.
        from command_fixtures import basic
        from project import Editor
        copy = Editor(basic()[0].project)
        made = mock.Mock()
        with mock.patch.dict(engines.WINDOW, {"data_dir": None, "folder": None}), \
                mock.patch.object(engines.EngineRunner, "from_settings", return_value=made) as settings:
            made.request.side_effect = RuntimeError("stop here")
            engines.configure(self.folder / "data", self.folder / "renders")
            with self.assertRaisesRegex(RuntimeError, "stop here"):
                copy.render_engine_layer("remotion", "LowerThird", {"title": "A"})
            settings.assert_called_once_with(self.folder / "data")
            self.assertEqual(made.request.call_args.args[-1], self.folder / "renders")
            copy.engine_data_dir, copy.engine_folder = self.folder / "own", self.folder / "own renders"
            with self.assertRaisesRegex(RuntimeError, "stop here"):
                copy.render_engine_layer("remotion", "LowerThird", {"title": "A"})
            self.assertEqual(settings.call_args.args[0], self.folder / "own", "an editor's own settings win")
            self.assertEqual(made.request.call_args.args[-1], self.folder / "own renders")

    def test_the_command_is_registered_with_its_fixture(self):
        spec = command_layer.get("engine.render_layer")
        self.assertEqual((spec.method, spec.example["fixture"], spec.goals), ("render_engine_layer", "engines", ()))
        self.assertEqual({param.name for param in spec.params}, {"engine", "composition", "props", "start_ms",
                                                                  "font", "behind_speaker", "record", "grow"})
        from command_fixtures import prepare
        editor, args = prepare(spec)
        self.assertIsInstance(editor.engine_runner, engines.FakeRunner, "the example never needs Node")
        result = editor.render_engine_layer(**args)
        self.assertEqual(result["composition"], "LowerThird")
        self.assertTrue(engines.FakeRunner.__doc__)
        self.assertIsNone(Editor.__dict__.get("engine_runner"), "the Editor has no runner until one is set")


if __name__ == "__main__":
    unittest.main()
