"""The generation adapter (generate.py; deep research of 13 November 2026, report 03 section 2.8, combined rank 25):
it refuses without a key, in Local mode, over the budget and for a retired model - before anything is sent -;
estimates first and records the cost on the video's ledger; saves the result in the asset library with the licence
"Generated" and its provenance; refuses a result with letters; places it with one undo (never over recitation);
makes a draft final and switches its clips; the Publishing AI-disclosure check sees the generated asset. Every test
uses generate.FakeService or a fake request function: no network."""

from __future__ import annotations

import base64
import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ai_budget
import ai_providers
import command_catalog
import command_fixtures
import generate
import generation_gate
from project import Editor, Project, clone_data

command_catalog.install_commands()

PROJECT = "project-under-test"
REPO = Path(__file__).resolve().parents[1]


def publishing_checks():
    full = "cutroom_extension_publishing.checks"
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, REPO / "extensions" / "publishing" / "checks.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    spec.loader.exec_module(module)
    return module


def picture_with_letters() -> bytes:
    import cv2
    import numpy as np
    picture = np.full((360, 640, 3), 200, np.uint8)
    cv2.putText(picture, "PEACE BE", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 2.2, (20, 20, 20), 5, cv2.LINE_AA)
    return cv2.imencode(".png", picture)[1].tobytes()


class Allowed:
    """A result check that lets everything through (the video tests: the fake bytes are not a real video)."""

    def problem(self) -> str:
        return ""

    def __call__(self, path, kind, *, seconds=0, switches=None):
        return generation_gate.Verdict(True)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="generate-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.service = generate.FakeService()

    def generator(self, **options) -> generate.Generator:
        made = generate.fixture_generator(self.folder, PROJECT, service=self.service, **options)
        made._today = "2026-11-13"
        return made

    def spent(self, generator) -> float:
        return generator.ledger.read(PROJECT)["spent_usd"]

    def assert_refused(self, generator, pattern, **request):
        with self.assertRaisesRegex(generate.GenerateError, pattern):
            generator.run(PROJECT, request.pop("prompt", "a calm desert at dawn"), **request)
        self.assertEqual(self.service.calls, [], "nothing was sent")
        self.assertEqual(self.spent(generator), 0.0, "nothing was spent")
        self.assertEqual(generator.library.assets(), [], "nothing was saved")

    def test_refused_without_a_key(self):
        self.assert_refused(self.generator(key=""), "Gemini is not connected.*Settings > Connections")

    def test_refused_for_a_local_video_and_a_video_without_a_mode(self):
        self.assert_refused(self.generator(mode="local"), "this video is Local")
        other = self.generator()
        with self.assertRaisesRegex(generate.GenerateError, "no AI mode yet"):
            other.run("another-video", "a calm desert at dawn")
        self.assertEqual(self.service.calls, [])

    def test_refused_over_the_budget_before_anything_is_sent(self):
        self.assert_refused(self.generator(budget_usd=0.02), "budget")
        generator = self.generator(budget_usd=0.05)
        generator.run(PROJECT, "a calm desert at dawn")
        self.assertAlmostEqual(self.spent(generator), 0.034)
        with self.assertRaisesRegex(generate.GenerateError, "budget"):
            generator.run(PROJECT, "a starry sky")
        self.assertEqual(len(self.service.calls), 1, "the second picture was not sent")

    def test_refused_for_a_retired_model_with_its_replacement_named(self):
        generator = self.generator()
        self.assert_refused(generator, "imagen-4 stopped working on 17 August 2026. Use gemini-nano-banana-2.1",
                            model="imagen-4")
        self.assert_refused(generator, "veo-3.1 stopped working on 22 October 2026. Use gemini-omni-1.2-flash",
                            model="veo-3.1", kind="video")
        self.assert_refused(generator, "not a Gemini model", model="midjourney-7")
        self.assert_refused(generator, "makes video, not image", model="gemini-omni-1.2-flash")

    def test_refused_by_the_gate_with_its_reason(self):
        self.assert_refused(self.generator(), "Real holy places", prompt="the Kaaba at night")
        self.assert_refused(self.generator(), "People", prompt="ایک آدمی بازار میں")
        self.assert_refused(self.generator(), "deferred", prompt="wind in the trees", kind="sound")

    def test_the_estimate_comes_first_and_the_cost_is_its_own_ledger_line(self):
        generator = self.generator()
        plan = generator.plan(PROJECT, "a calm desert at dawn")
        self.assertEqual((plan.model, plan.unit, plan.amount), ("gemini-nano-banana-2.1", "image", 1.0))
        self.assertAlmostEqual(plan.estimate.likely_usd, 0.034)
        self.assertIn("1K picture", plan.words())
        self.assertEqual(self.service.calls, [], "a plan sends nothing")
        final = generator.plan(PROJECT, "a calm desert at dawn", quality="final")
        self.assertAlmostEqual(final.estimate.likely_usd, 0.050)
        video = generator.plan(PROJECT, "waves on a beach", kind="video", seconds=5)
        self.assertEqual((video.model, video.unit), ("gemini-omni-1.2-flash", "second_360p"))
        self.assertAlmostEqual(video.estimate.likely_usd, 0.10)
        generator.run(PROJECT, "a calm desert at dawn")
        request = generator.ledger.read(PROJECT)["requests"][-1]
        self.assertEqual((request["task"], request["unit"], request["provider"]), ("generate", "image", "gemini"))
        self.assertAlmostEqual(request["usd"], 0.034)

    def test_the_result_is_saved_with_its_provenance_and_the_prompt_sent_says_no_people_no_text(self):
        generator = self.generator()
        result = generator.run(PROJECT, "a calm desert at dawn", aspect="9:16")
        call = self.service.calls[0]
        self.assertEqual((call["model"], call["aspect"], call["size"]), ("gemini-nano-banana-2.1", "9:16", "1K"))
        self.assertIn("no people", call["prompt"].lower())
        self.assertIn("no text", call["prompt"].lower())
        record = generator.library.get(result["library_id"])
        provenance = record["provenance"]
        self.assertEqual(provenance["license"], "Generated")
        self.assertEqual(provenance["source_id"], "gemini-nano-banana-2.1")
        self.assertIn("2026-11-13", provenance["credit"])
        generation = record["generation"]
        self.assertEqual(generation["prompt"], "a calm desert at dawn")
        self.assertEqual((generation["model"], generation["date"], generation["quality"]),
                         ("gemini-nano-banana-2.1", "2026-11-13", "draft"))
        self.assertTrue(generation["synthid"].startswith("expected"))
        self.assertIn("generated", record["tags"])
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual((result["width"], result["height"]), (36, 64))
        self.assertEqual(list((self.folder / "generated" / "work").iterdir()), [], "the work copy is gone")

    def test_a_result_with_letters_is_refused_and_its_cost_is_said(self):
        import burned_text
        if not burned_text.available():
            self.skipTest("OpenCV is not installed")
        self.service.picture = picture_with_letters()
        generator = self.generator()
        with self.assertRaisesRegex(generate.GenerateError, r"Text in the picture.*not used\. It cost \$0\.03"):
            generator.run(PROJECT, "a calm desert at dawn")
        self.assertEqual(generator.library.assets(), [], "never saved, never placed")
        self.assertAlmostEqual(self.spent(generator), 0.034, msg="the request was paid for")

    def test_a_service_failure_costs_nothing_and_says_why_without_the_key(self):
        key = "AIzaFixtureKeyNotReal000000000000000000"
        self.service.error = ai_providers.ProviderError(f"The model service answered 500 for {key}.")
        generator = self.generator()
        with self.assertRaises(generate.GenerateError) as caught:
            generator.run(PROJECT, "a calm desert at dawn")
        self.assertIn("Gemini could not make it", str(caught.exception))
        self.assertNotIn(key, str(caught.exception))
        self.assertEqual(self.spent(generator), 0.0)

    def test_a_short_video_draft_is_made_only_with_a_current_video_model(self):
        self.assertTrue(generate.video_available("2026-11-13"))
        self.assertEqual(generate.default_model("video", today="2026-11-13"), "gemini-omni-1.2-flash")
        self.service.video_bytes = b"not really a video"
        generator = generate.Generator(self.folder, settings=ai_providers.AISettings(
            self.folder, secrets=generate.MemorySecrets({"gemini": "AIzaFixtureKeyNotReal000000000000000000"})),
            service_factory=lambda _key: self.service, checker=Allowed(), today="2026-11-13")
        generator.ledger.set_mode(PROJECT, "mixed", 1.0)
        result = generator.run(PROJECT, "waves on a beach at dusk", kind="video", seconds=4)
        self.assertEqual(self.service.calls[0]["size"], "360p")
        self.assertEqual(self.service.calls[0]["seconds"], 4)
        self.assertIn("no music", self.service.calls[0]["prompt"].lower())
        record = generator.library.get(result["library_id"])
        self.assertEqual((record["kind"], record["generation"]["sound"]), ("video", "stripped"))
        self.assertAlmostEqual(self.spent(generator), 0.08)
        self.assertEqual(generate.default_model("video", today="2099-01-01"), "gemini-omni-1.2-flash")


class EditorTests(unittest.TestCase):
    def editor(self):
        editor, refs = command_fixtures.generate()
        return editor, refs, editor.generator

    def test_the_command_places_the_picture_in_one_undo_on_a_free_track_sound_off(self):
        editor, _refs, generator = self.editor()
        before = clone_data(editor.project)
        placed = editor.generate_media("a calm desert at dawn", at_ms=2000)
        clip = editor.project.clip(placed["clip_id"])
        source = editor.project.source(placed["source_id"])
        self.assertEqual((clip.start_ms, clip.duration_ms, clip.sound), (2000, 5000, False))
        self.assertEqual(source.media_type, "Image")
        self.assertEqual(Path(source.path), Path(generator.library.path(placed["library_id"])).resolve())
        track = editor.project.track(clip.track_id)
        self.assertEqual(track.name, generate.TRACK_NAME, "v1 and v2 are busy at 2 s: a new track")
        self.assertEqual(editor.project.tracks.index(track),
                         max(index for index, item in enumerate(editor.project.tracks) if item.kind == "Video"))
        self.assertEqual(editor.command_history[-1].id, "media.generate")
        editor.undo()
        self.assertEqual(editor.project, before, "one undo takes it all back")
        self.assertTrue(Path(generator.library.path(placed["library_id"])).is_file(), "the library keeps it")

    def test_a_shot_over_recitation_is_refused_before_anything_is_sent(self):
        editor, refs, generator = self.editor()
        editor.set_source_protected_ranges(refs["talk"], [[0, 60000]])
        with self.assertRaisesRegex(ValueError, "protected part.*Nothing was sent"):
            editor.generate_media("a calm desert at dawn", at_ms=2000)
        self.assertEqual(generator.service.calls, [])
        self.assertEqual(generator.library.assets(), [])

    def test_the_command_refuses_without_a_generator_and_says_where(self):
        editor = Editor(Project.new("Plain"))
        with self.assertRaisesRegex(ValueError, "Generate B-roll Picture"):
            editor.generate_media("a calm desert at dawn")

    def test_make_it_final_sends_the_draft_and_switches_its_clips_in_one_undo(self):
        editor, _refs, generator = self.editor()
        draft = editor.generate_media("a calm desert at dawn", at_ms=30000)
        before = clone_data(editor.project)
        final = editor.generate_media(draft_id=draft["library_id"])
        call = generator.service.calls[-1]
        self.assertEqual((call["size"], call["reference"]), ("2K", True))
        self.assertEqual(final["switched"], [draft["clip_id"]])
        self.assertEqual(final["quality"], "final")
        self.assertNotEqual(editor.project.clip(draft["clip_id"]).source_id, draft["source_id"])
        self.assertEqual(len(editor.project.clips), len(before.clips), "no new clip: the draft's clip switched")
        self.assertAlmostEqual(generator.ledger.read(editor.project.id)["spent_usd"], 0.034 + 0.050)
        record = generator.library.get(final["library_id"])
        self.assertEqual(record["generation"]["draft_of"], draft["library_id"])
        with self.assertRaisesRegex(ValueError, "already final"):
            editor.generate_media(draft_id=final["library_id"])
        editor.undo()
        self.assertEqual(editor.project, before)

    def test_the_window_places_what_its_worker_made(self):
        editor, _refs, generator = self.editor()
        made = generator.run(editor.project.id, "an old parchment paper texture", aspect="1:1")
        placed = editor.generate_media(library_id=made["library_id"], at_ms=40000)
        self.assertEqual(editor.project.clip(placed["clip_id"]).start_ms, 40000)
        self.assertEqual(len(generator.service.calls), 1, "placing sends nothing")
        bin_only = editor.generate_media(library_id=made["library_id"], place=False)
        self.assertEqual((bin_only["clip_id"], bin_only["source_id"]), ("", placed["source_id"]),
                         "the same file is one Media Bin item")

    def test_the_ai_disclosure_check_sees_the_generated_picture(self):
        checks = publishing_checks()
        editor, _refs, generator = self.editor()
        placed = editor.generate_media("a starry night sky over the sea", at_ms=30000)
        records = generate.generated_records(generator.library)
        self.assertEqual(list(records), [placed["library_id"]])
        self.assertEqual(records[placed["library_id"]]["licence"], checks.GENERATED_LICENCE)
        source = editor.project.source(placed["source_id"])
        self.assertEqual(checks.library_file(source.path), placed["library_id"])
        facts = {**checks.facts_of(editor.project), "library_generated": records}
        result = checks.ai_disclosure(checks.Context(package={"title": "x"}, facts=facts, platform="youtube"))
        self.assertTrue(result[0]["ok"])
        self.assertIn("containsSyntheticMedia", result[0]["message"])
        self.assertIn("is set", result[0]["message"])
        self.assertTrue(checks.ai_label({"ai_media": "auto"}, facts))
        refused = checks.ai_disclosure(checks.Context(package={"title": "x", "ai_media": "no"}, facts=facts,
                                                      platform="youtube"))
        self.assertEqual([item["id"] for item in refused], ["ai_disclosure:off"])


class ServiceTests(unittest.TestCase):
    """GeminiService's requests, answered by a fake request function (ai_providers._request's shape)."""

    def test_a_picture_request_and_its_answer(self):
        sent = []
        png = generate.fixture_png()

        def request(url, *, body=None, headers=None, timeout=300):
            sent.append((url, body, headers))
            return {"candidates": [{"content": {"parts": [{"inlineData": {
                "mimeType": "image/png", "data": base64.b64encode(png).decode("ascii")}}]}}]}
        service = generate.GeminiService("AIzaKey", request=request)
        data, suffix = service.image("gemini-nano-banana-2.1", "a sky", aspect="16:9", size="2K", reference=png)
        self.assertEqual((data, suffix), (png, ".png"))
        url, body, headers = sent[0]
        self.assertTrue(url.endswith("/models/gemini-nano-banana-2.1:generateContent"))
        self.assertEqual(headers, {"x-goog-api-key": "AIzaKey"})
        self.assertEqual(body["generationConfig"]["responseModalities"], ["IMAGE"])
        self.assertEqual(body["generationConfig"]["imageConfig"], {"aspectRatio": "16:9", "imageSize": "2K"})
        self.assertEqual(body["contents"][0]["parts"][0]["inline_data"]["mime_type"], "image/png")
        refused = generate.GeminiService("k", request=lambda *a, **k: {"promptFeedback": {"blockReason": "SAFETY"}})
        with self.assertRaisesRegex(generate.GenerateError, "refused the description \\(SAFETY\\)"):
            refused.image("m", "x", aspect="1:1", size="1K")

    def test_a_video_request_is_asked_again_until_done_then_downloaded(self):
        answers = [{"name": "operations/abc", "done": False}, {"name": "operations/abc", "done": False},
                   {"name": "operations/abc", "done": True, "response": {"generateVideoResponse": {
                       "generatedSamples": [{"video": {"uri": "https://example.invalid/v.mp4"}}]}}}]
        urls, waits, downloads = [], [], []

        def request(url, *, body=None, headers=None, timeout=300):
            urls.append((url, body))
            return answers.pop(0)
        service = generate.GeminiService("k", request=request, sleep=waits.append,
                                         download=lambda url: downloads.append(url) or b"mp4 bytes")
        data, suffix = service.video("gemini-omni-1.2-flash", "waves", aspect="9:16", seconds=4, size="360p")
        self.assertEqual((data, suffix), (b"mp4 bytes", ".mp4"))
        self.assertTrue(urls[0][0].endswith(":predictLongRunning"))
        self.assertEqual(urls[0][1]["parameters"], {"aspectRatio": "9:16", "resolution": "360p",
                                                    "durationSeconds": 4, "sampleCount": 1})
        self.assertTrue(urls[1][0].endswith("/operations/abc"))
        self.assertEqual(len(waits), 2)
        self.assertEqual(downloads, ["https://example.invalid/v.mp4"])
        failing = generate.GeminiService("k", request=lambda *a, **k: {"done": True, "error": {"message": "quota"}})
        with self.assertRaisesRegex(generate.GenerateError, "quota"):
            failing.video("m", "x", aspect="16:9", seconds=4, size="360p")


class DialogTests(unittest.TestCase):
    """Picture and Motion > Generate B-roll Picture... on a small stand-in window (the editor of the "generate"
    fixture, a job runner that runs at once)."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def window(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QMainWindow
        editor, _refs = command_fixtures.generate()
        window = QMainWindow()
        self.addCleanup(window.deleteLater)
        window.editor, window.job, window.data_dir = editor, None, editor.generator.data_dir
        window._generator = editor.generator
        window.timeline = SimpleNamespace(selected_clip_id="")
        window.playhead_ms = lambda: 30000
        window._start_job = lambda work, done, _label, _kind: done(work(None, None))
        return window

    def test_the_dialog_shows_the_refusal_or_the_price_as_the_owner_types(self):
        import generate_dialog
        window = self.window()
        dialog = generate_dialog.GenerateDialog(window, window._generator)
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.go.isEnabled(), "nothing to generate yet")
        dialog.prompt.setPlainText("the Kaaba at night")
        self.assertFalse(dialog.go.isEnabled())
        self.assertIn("Real holy places", dialog.check.text())
        dialog.prompt.setPlainText("a calm desert at dawn")
        self.assertTrue(dialog.go.isEnabled())
        self.assertIn("$0.03", dialog.check.text())
        self.assertIn("Left in this video's budget: $1.00", dialog.check.text())
        self.assertEqual(window._generator.service.calls, [], "typing sends nothing")
        self.assertIn("only the words of your description", generate_dialog.LEAVES)

    def test_generate_places_the_result_at_the_playhead_and_make_it_final_switches_it(self):
        from unittest import mock
        from PySide6.QtWidgets import QDialog
        import generate_dialog
        window = self.window()
        messages = []
        window.statusBar().showMessage = messages.append

        def accept_with(choice):
            def run(dialog):
                dialog.choice = choice
                return QDialog.DialogCode.Accepted
            return run
        choice = {"prompt": "a calm desert at dawn", "kind": "image", "quality": "draft", "aspect": "16:9",
                  "seconds": 5, "place": True}
        with mock.patch.object(generate_dialog.GenerateDialog, "exec", accept_with(choice)):
            generate_dialog.open_for_window(window)
        clip = next(item for item in window.editor.project.clips if item.start_ms == 30000)
        self.assertIn("placed at the playhead", messages[-1])
        window.timeline.selected_clip_id = clip.id
        draft = generate_dialog.selected_draft(window, window._generator)
        self.assertTrue(draft)
        with mock.patch.object(generate_dialog.GenerateDialog, "exec",
                               accept_with({"draft_id": draft, "place": True})):
            generate_dialog.open_for_window(window)
        self.assertIn("its clips now use it", messages[-1])
        self.assertEqual(window._generator.service.calls[-1]["size"], "2K")


class CostTableTests(unittest.TestCase):
    def test_the_qualities_are_priced_in_the_model_table(self):
        for kind, units in generate.QUALITY_UNITS.items():
            model = generate.default_model(kind, today="2026-11-13")
            for unit in units.values():
                with self.subTest(kind=kind, unit=unit):
                    value, note = ai_budget.unit_price("gemini", model, unit, "2026-11-13")
                    self.assertGreater(value, 0)
                    self.assertEqual(note, "")


if __name__ == "__main__":
    unittest.main()
