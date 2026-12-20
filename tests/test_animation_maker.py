"""animation_maker: Vidu makes a new Remotion animation with Claude (no Node, no network: a fake provider, a fake
type check and a fake runner). The real end-to-end run is skipped unless CUTROOM_REAL_MAKER=1."""

import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import unittest

import animation_maker as maker
import engines

GOOD_TSX = '''// Coins stack up while a label counts the income.
import React from "react";
import { fade, useClock } from "../lib/anim";
import { FontGate } from "../lib/fonts";
import { Box } from "../lib/shapes";
import { rgba, Txt } from "../lib/text";

export type CoinStackProps = {
  title: string;
  coins: number;
  size: number;
  x: number;
  y: number;
  accent: string;
  fontFamily: string;
  fontFile: string;
};

const Body: React.FC<CoinStackProps> = (a) => {
  const { t, D, W, H } = useClock();
  return (
    <div style={{ position: "absolute", inset: 0, opacity: fade(t, D) }}>
      <Box x={a.x * W} y={a.y * H} w={a.size * W} h={0.2 * W} fill={rgba("#0f1013", 0.86)} />
      <Txt text={a.title} px={0.04 * W} x={a.x * W} y={a.y * H} color="#ffffff" />
    </div>
  );
};

export const CoinStack: React.FC<CoinStackProps> = (props) => (
  <FontGate fontFamily={props.fontFamily} fontFile={props.fontFile}>
    <Body {...props} />
  </FontGate>
);
'''

GOOD_PROPS = {"title": "How can a video editor {make} money", "coins": 6, "size": 0.6, "x": 0.5, "y": 0.66,
              "accent": "#2f7bf6", "fontFamily": "", "fontFile": ""}


def good_answer(**changes):
    answer = {"name": "CoinStack", "tsx": GOOD_TSX, "props": dict(GOOD_PROPS), "duration_frames": 75,
              "why": "Coins show the income growing."}
    answer.update(changes)
    return answer


class FakeProvider:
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


class FakeTsc:
    """The queued error lists in order ([] once the queue is empty)."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = 0

    def __call__(self, folder):
        self.calls += 1
        return self.results.pop(0) if self.results else []


class FakeRunner(engines.BaseRunner):
    """Finds the test project by its real files (engines.scan_remotion reads the Root.tsx written) and writes a
    stand-in render."""

    def __init__(self, folder: Path, output_dir: Path, *, fail: str = ""):
        super().__init__(output_dir)
        self.folder = folder
        self.fail = fail
        self.renders = []
        self.last_log = ["Bundling 100%", "TypeError: a.coins.map is not a function"] if fail else []

    def projects(self):
        return [engines.EngineProject("remotion", self.folder.name, self.folder, self.folder / "cli.js", "4.0-fake",
                                      self.folder / "src" / "index.ts")]

    def produce(self, request, progress, cancel_event):
        if self.fail:
            raise engines.EngineError(self.fail)
        self.renders.append(request)
        if progress:
            progress(0.5, "Rendered 1/2")
        request.output.write_bytes(b"fake render " + request.key.encode("ascii"))


class FakeFrames:
    """The frame facts in order (the last one stays)."""

    def __init__(self, *facts):
        self.facts = list(facts) or [{"visible": 0.08, "opaque": 0.0}]
        self.calls = []

    def __call__(self, path, at_seconds):
        self.calls.append((path, at_seconds))
        return self.facts.pop(0) if len(self.facts) > 1 else self.facts[0]


class MakerCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="cutroom-maker-test-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.folder = self.root / "remotion" / "vidu-made"
        (self.folder / "src" / "lib").mkdir(parents=True)
        (self.folder / "src" / "index.ts").write_text('import { registerRoot } from "remotion";\n', encoding="utf-8")
        maker.write_root(self.folder, [])
        self.runner = FakeRunner(self.folder, self.root / "renders")

    def make(self, provider, *, tsc=None, frames=None, runner=None, **kwargs):
        options = {"width": 720, "height": 1280, "fps": 30, "seconds": 2.5}
        options.update(kwargs)
        return maker.make("coins stacking up as income grows", "How can a video editor make money",
                          provider=provider, folder=self.folder, runner=runner or self.runner,
                          tsc=tsc or FakeTsc(), frames_of=frames or FakeFrames(), **options)

    def made_files(self):
        return sorted(path.name for path in maker.made_dir(self.folder).glob("*.tsx"))

    def root_file(self):
        return (self.folder / "src" / "Root.tsx").read_text(encoding="utf-8")


class RequestTests(MakerCase):
    def test_the_request_carries_the_house_rules_the_helpers_and_the_words(self):
        provider = FakeProvider(good_answer())
        self.make(provider)
        call = provider.calls[0]
        system, prompt = call["system"], call["prompt"]
        for words in ("b1v03", "Glass Blue", "transparent", "fit(text, px, room)", "GSAP", "no network", "Urdu",
                      "right to left", "#f3e3bd", "x, y", "accent", "\"|\"", "readable on bright footage"):
            self.assertIn(words, system)
        self.assertIn("coins stacking up as income grows", prompt)
        self.assertIn('"How can a video editor make money"', prompt)
        self.assertIn("720x1280 at 30 frames per second", prompt)
        self.assertIn("duration_frames 75", prompt)
        for export in ("useClock()", "FontGate", "Box:", "Txt:", "useMeasure()", "numberText", "seeded"):
            self.assertIn(export, prompt)
        self.assertIn("export const StatCardExample", prompt)
        self.assertEqual(call["schema"]["required"], ["name", "tsx", "props", "duration_frames", "why"])
        self.assertNotIn("images", call)  # Text only: no media is ever sent.

    def test_a_provider_that_reports_progress_gets_cancel_and_progress(self):
        provider = FakeProvider(good_answer())
        provider.reports_progress = True
        heard = []
        self.make(provider, progress=lambda fraction, words: heard.append((fraction, words)))
        self.assertIn("cancel_event", provider.calls[0])
        self.assertTrue(callable(provider.calls[0]["progress"]))
        self.assertEqual(heard[-1], (1.0, "Done"))
        self.assertTrue(all(0 <= fraction <= 1 for fraction, _words in heard))


class GoodAnswerTests(MakerCase):
    def test_a_good_answer_writes_the_file_the_root_entry_renders_and_is_recorded(self):
        result = self.make(FakeProvider(good_answer()))
        self.assertEqual(self.made_files(), ["CoinStack.tsx"])
        self.assertEqual((maker.made_dir(self.folder) / "CoinStack.tsx").read_text(encoding="utf-8"), GOOD_TSX)
        root = self.root_file()
        self.assertIn('import { CoinStack, CoinStackProps } from "./made/CoinStack";', root)
        self.assertIn('id="CoinStack"', root)
        self.assertEqual(root.count("<Composition"), 1)
        # engines reads the entry back without Node, with the same flat defaults ("{" in words survives).
        project = self.runner.projects()[0]
        [composition] = engines.scan_remotion(project)
        self.assertEqual((composition.id, composition.width, composition.height, composition.frames),
                         ("CoinStack", 720, 1280, 75))
        self.assertEqual(composition.props, GOOD_PROPS)
        [request] = self.runner.renders
        self.assertEqual((request.width, request.height, request.frames), (720, 1280, 75))
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual((result["composition"], result["engine_name"], result["seconds"], result["calls"]),
                         ("CoinStack", "vidu-made/CoinStack", 2.5, 1))
        self.assertEqual(result["props"], GOOD_PROPS)
        [record] = maker.load_index(self.folder)["pieces"]
        self.assertEqual((record["name"], record["description"], record["said"]),
                         ("CoinStack", "coins stacking up as income grows", "How can a video editor make money"))
        self.assertEqual(record["props"], GOOD_PROPS)
        self.assertEqual(len(record["renders"]), 1)

    def test_a_phones_ratio_rate_makes_the_piece(self):
        # 1 Dec 2026: his 59.94 fps video ("60000/1001") got no new animation - float() of the ratio text failed.
        provider = FakeProvider(good_answer(duration_frames=150))
        result = self.make(provider, fps="60000/1001")
        self.assertIn("59.94", provider.calls[0]["prompt"])
        [request] = self.runner.renders
        self.assertEqual((request.fps, request.frames), ("60000/1001", 150))
        self.assertIn("fps={59.94", self.root_file())  # Root.tsx takes a number, never the ratio's text.
        self.assertEqual(result["composition"], "CoinStack")
        with self.assertRaises(maker.MakerError):
            self.make(FakeProvider(good_answer()), fps="fast")

    def test_the_accent_asked_for_wins_and_the_length_stays_near_the_asked_one(self):
        result = self.make(FakeProvider(good_answer(duration_frames=900)), accent="#e0a020")
        self.assertEqual(result["props"]["accent"], "#e0a020")
        [composition] = engines.scan_remotion(self.runner.projects()[0])
        self.assertEqual(composition.frames, 112)  # At most one and a half times the asked 75 frames.

    def test_a_second_piece_keeps_the_first_and_a_taken_name_gets_a_number(self):
        self.make(FakeProvider(good_answer()))
        result = self.make(FakeProvider(good_answer()))
        self.assertEqual(result["composition"], "CoinStack2")
        self.assertEqual(self.made_files(), ["CoinStack.tsx", "CoinStack2.tsx"])
        second = (maker.made_dir(self.folder) / "CoinStack2.tsx").read_text(encoding="utf-8")
        self.assertIn("export const CoinStack2: React.FC<CoinStack2Props>", second)
        self.assertNotIn("CoinStackProps", second)
        ids = sorted(item.id for item in engines.scan_remotion(self.runner.projects()[0]))
        self.assertEqual(ids, ["CoinStack", "CoinStack2"])
        self.assertEqual([item["name"] for item in maker.load_index(self.folder)["pieces"]],
                         ["CoinStack", "CoinStack2"])


class CorrectionTests(MakerCase):
    def test_a_typescript_error_gets_one_correction_with_the_errors(self):
        error = "src/made/CoinStack.tsx(21,7): error TS2322: Type 'string' is not assignable to type 'number'."
        provider = FakeProvider(good_answer(), good_answer())
        tsc = FakeTsc([error], [])
        result = self.make(provider, tsc=tsc)
        self.assertEqual((len(provider.calls), tsc.calls, result["calls"]), (2, 2, 2))
        self.assertIn(error, provider.calls[1]["prompt"])
        self.assertIn("YOUR EARLIER ANSWER", provider.calls[1]["prompt"])
        self.assertEqual(self.made_files(), ["CoinStack.tsx"])
        self.assertTrue(any("TypeScript" in note for note in result["notes"]))

    def test_a_typescript_error_after_the_correction_removes_the_file_and_the_entry(self):
        self.make(FakeProvider(good_answer()))  # An older piece that must stay.
        error = "src/made/CoinStack2.tsx(3,1): error TS2307: Cannot find module."
        provider = FakeProvider(good_answer(), good_answer())
        with self.assertRaises(maker.MakerError) as raised:
            self.make(provider, tsc=FakeTsc([error], [error]))
        self.assertIn("after one correction", str(raised.exception))
        self.assertEqual(len(provider.calls), 2)
        self.assertEqual(self.made_files(), ["CoinStack.tsx"])
        self.assertNotIn("CoinStack2", self.root_file())
        self.assertEqual([item.id for item in engines.scan_remotion(self.runner.projects()[0])], ["CoinStack"])
        self.assertEqual([item["name"] for item in maker.load_index(self.folder)["pieces"]], ["CoinStack"])

    def test_errors_in_older_files_are_not_the_new_pieces_fault(self):
        other = "src/made/OldPiece.tsx(1,1): error TS1005: ';' expected."
        provider = FakeProvider(good_answer())
        self.make(provider, tsc=FakeTsc([other]))
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(maker.own_errors([other, "src/Root.tsx(9,3): error TS2304: x", "error TS5083: config"],
                                          "CoinStack"),
                         ["src/Root.tsx(9,3): error TS2304: x", "error TS5083: config"])

    def test_an_empty_render_gets_one_correction_then_is_refused(self):
        empty = {"visible": 0.0, "opaque": 0.0}
        provider = FakeProvider(good_answer(), good_answer())
        with self.assertRaises(maker.MakerError) as raised:
            self.make(provider, frames=FakeFrames(empty))
        self.assertIn("renders wrong", str(raised.exception))
        self.assertIn("middle frame is empty", provider.calls[1]["prompt"])
        self.assertEqual(self.made_files(), [])
        self.assertEqual(maker.load_index(self.folder)["pieces"], [])

    def test_a_filled_background_is_sent_back_once(self):
        filled = {"visible": 1.0, "opaque": 1.0}
        good = {"visible": 0.1, "opaque": 0.0}
        provider = FakeProvider(good_answer(), good_answer())
        result = self.make(provider, frames=FakeFrames(filled, filled, filled, good))
        self.assertIn("background is not transparent", provider.calls[1]["prompt"])
        self.assertEqual(result["composition"], "CoinStack")

    def test_a_render_that_fails_on_the_code_sends_the_log_back_once(self):
        runner = FakeRunner(self.folder, self.root / "renders", fail="Remotion stopped (exit code 1): TypeError")
        provider = FakeProvider(good_answer(), good_answer())
        with self.assertRaises(engines.EngineError):
            self.make(provider, runner=runner)
        self.assertIn("a.coins.map is not a function", provider.calls[1]["prompt"])
        self.assertEqual(self.made_files(), [])

    def test_a_render_timeout_is_not_sent_back(self):
        runner = FakeRunner(self.folder, self.root / "renders", fail="The render took longer than 240 seconds")
        provider = FakeProvider(good_answer())
        with self.assertRaises(engines.EngineError):
            self.make(provider, runner=runner)
        self.assertEqual(len(provider.calls), 1)
        self.assertEqual(self.made_files(), [])

    def test_cancel_stops_before_anything_is_kept(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            self.make(FakeProvider(good_answer()), cancel_event=stop)
        self.assertEqual(self.made_files(), [])


class RefusedTests(MakerCase):
    def test_a_bad_name_or_an_import_outside_the_list_is_refused_before_writing(self):
        bad_import = GOOD_TSX.replace('import { Box } from "../lib/shapes";',
                                      'import { Box } from "../lib/shapes";\nimport gsap from "gsap";')
        provider = FakeProvider(good_answer(name="coin stack"), good_answer(tsx=bad_import))
        tsc = FakeTsc()
        with self.assertRaises(maker.MakerError) as raised:
            self.make(provider, tsc=tsc)
        self.assertIn("even after one correction", str(raised.exception))
        self.assertIn("PascalCase", provider.calls[1]["prompt"])
        self.assertEqual((len(provider.calls), tsc.calls, self.made_files()), (2, 0, []))
        self.assertEqual(self.runner.renders, [])

    def test_the_house_rules_in_code(self):
        def problems(old, new):
            return " | ".join(maker.code_problems(GOOD_TSX.replace(old, new), "CoinStack"))

        self.assertEqual(maker.code_problems(GOOD_TSX, "CoinStack"), [])
        self.assertIn("lodash", problems('from "react";', 'from "react";\nimport { map } from "lodash";'))
        self.assertIn("no export Sparkle", problems("{ Box }", "{ Box, Sparkle }"))
        self.assertIn("no export staticFile", problems("{ fade, useClock }", "{ fade, useClock, staticFile }"))
        self.assertIn("network", problems("const { t", "fetch(\"x\");\n  const { t"))
        self.assertIn("web address", problems("#0f1013", "url(https://cdn.example.com/a.png)"))
        self.assertIn("Math.random", problems("0.2 * W", "Math.random() * W"))
        self.assertIn("timers", problems("const { t", "setTimeout(() => 0, 1);\n  const { t"))
        self.assertIn("GSAP", problems("const { t", "gsap.to(\".coin\", {});\n  const { t"))
        self.assertIn("export const CoinPile", maker.code_problems(GOOD_TSX, "CoinPile")[0])
        no_gate = (GOOD_TSX.replace('import { FontGate } from "../lib/fonts";\n', "")
                   .replace("<FontGate fontFamily={props.fontFamily} fontFile={props.fontFile}>", "<>")
                   .replace("</FontGate>", "</>"))
        self.assertIn("FontGate", " | ".join(maker.code_problems(no_gate, "CoinStack")))
        svg = GOOD_TSX.replace("<Box x", '<svg xmlns="http://www.w3.org/2000/svg" />\n      <Box x')
        self.assertEqual(maker.code_problems(svg, "CoinStack"), [])  # SVG's own namespace is not the network.

    def test_settings_are_flat_with_the_required_ones(self):
        self.assertEqual(maker.prop_problems(GOOD_PROPS), [])
        wrong = maker.prop_problems({"items": ["a", "b"], "Title": "x", "x": "0.5", "accent": "blue", "y": 0.6,
                                     "size": 0.5, "fontFamily": "", "fontFile": ""})
        text = " | ".join(wrong)
        self.assertIn("a list is one text", text)
        self.assertIn("camelCase", text)
        self.assertIn("x must be a number", text)
        self.assertIn("accent must be a \"#rrggbb\" colour", text)
        self.assertIn("the setting size is missing", " | ".join(maker.prop_problems({"x": 0.5})))


class LibraryTests(MakerCase):
    def test_the_index_finds_a_made_piece_by_its_words_and_renders_it_again(self):
        self.make(FakeProvider(good_answer()))
        found = maker.find("coin stacks up while the income grows", self.folder)
        self.assertEqual(found["name"], "CoinStack")
        self.assertGreaterEqual(found["score"], 0.5)
        self.assertIsNone(maker.find("a calendar of thirty days", self.folder))
        self.assertIsNone(maker.find("", self.folder))
        again = maker.render_made("CoinStack", {"title": "Clients pay monthly"}, width=1080, height=1920,
                                  folder=self.folder, runner=self.runner)
        self.assertEqual((again["width"], again["height"], again["engine_name"]), (1080, 1920, "vidu-made/CoinStack"))
        self.assertEqual(again["props"]["title"], "Clients pay monthly")
        [record] = maker.load_index(self.folder)["pieces"]
        self.assertEqual(len(record["renders"]), 2)
        with self.assertRaises(engines.EngineError):
            maker.render_made("CoinStack", {"colour": "#ffffff"}, folder=self.folder, runner=self.runner)
        with self.assertRaises(maker.MakerError):
            maker.render_made("Nothing", folder=self.folder, runner=self.runner)

    def test_root_text_values_round_trip_through_engines(self):
        props = {"label": "a {b} \"c\" اردو", "share": 0.00001, "count": 3, "on": True, "accent": "#2f7bf6"}
        text = maker.root_text([{"name": "Thing", "props": props, "frames": 60, "fps": 29.97, "width": 720,
                                 "height": 1280}])
        (self.folder / "src" / "Root.tsx").write_text(text, encoding="utf-8")
        [composition] = engines.scan_remotion(self.runner.projects()[0])
        self.assertEqual(composition.props, props)
        self.assertEqual((composition.fps, composition.frames), (29.97, 60))
        self.assertEqual(composition.kinds["accent"], "color")

    def test_bad_inputs_are_refused_in_words(self):
        for kwargs, words in (({"seconds": 40}, "seconds"), ({"accent": "blue"}, "colour"),
                              ({"width": 4}, "size")):
            with self.assertRaises(maker.MakerError) as raised:
                self.make(FakeProvider(), **kwargs)
            self.assertIn(words, str(raised.exception))
        with self.assertRaises(maker.MakerError):
            maker.make(" ", provider=FakeProvider(), folder=self.folder)
        with self.assertRaises(maker.MakerError):
            maker.make("x", provider=FakeProvider(), folder=self.root)  # No src\lib there.


@unittest.skipUnless(os.environ.get("CUTROOM_REAL_MAKER") == "1",
                     "Set CUTROOM_REAL_MAKER=1 to ask Claude (CLI) and render with the real Remotion project.")
class RealMakerTests(unittest.TestCase):
    """One real run: Claude through the Claude Code CLI, TypeScript and Remotion in the vidu-made project
    (CUTROOM_MAKER_FOLDER, else the engine folders). It uses the owner's Claude usage and minutes of rendering."""

    def test_claude_makes_a_piece_that_renders(self):
        import ai_providers
        folder = os.environ.get("CUTROOM_MAKER_FOLDER") or maker.default_folder()
        result = maker.make("coins stacking up as income grows", "How can a video editor make money",
                            provider=ai_providers.make("claude_cli", model="opus"), width=720, height=1280,
                            folder=folder)
        self.assertTrue(Path(result["path"]).is_file())
        self.assertGreater(min(result["frames"][1:]), maker.VISIBLE_SHARE)
        print(json.dumps(result, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
