"""Local / Paid / Mixed AI per video with a budget in US dollars (owner's decisions X7, R18, P01, P02 of 12 November
2026): the routing of every task by the video's mode, the dated price table, the estimate before a paid request,
the stop before a request that could pass the budget (approve this one / raise the budget / switch to Local /
cancel; nobody to ask: stop), the running total from the provider's own token counts, the question asked once per
video (and not at all with "Use this every time" or with no paid provider connected), and Model Settings'
Advanced part. No network: scripted providers, and a fake HTTP function for the request bodies."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

import ai_budget
import ai_providers
from ai_budget import BudgetStop, Guard, GuardedProvider, VideoLedger
from ai_providers import AISettings, NO_MODEL, PROVIDERS

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SMALL_PC = {"memory_gb": 8.0, "adapters": [], "graphics_card": False}


def _settings(folder, keys=()):
    """AISettings with keys for ``keys`` (no Windows key store in the test)."""
    settings = AISettings(folder)
    patcher = mock.patch.object(settings, "key", side_effect=lambda provider: "k" if provider in keys else "")
    patcher.start()
    return settings, patcher


class Model:
    """A scripted provider: answers in order, reports ``usage`` as its last_usage when given."""
    id, model = "scripted", "test"

    def __init__(self, *answers, usage=None):
        self.answers = list(answers)
        self.usage = usage
        self.sent = []
        self.last_usage = None

    def complete_json(self, system, prompt, schema, **options):
        self.sent.append(prompt)
        if self.usage is not None:
            self.last_usage = dict(self.usage)
        return self.answers.pop(0)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        hardware = mock.patch.object(ai_providers, "_pc_check", return_value=dict(SMALL_PC))
        hardware.start()
        self.addCleanup(hardware.stop)

    def test_the_routing_table(self):
        self.assertEqual(ai_budget.MIXED_PAID, {"plan", "vision", "rank", "role:director", "role:editor",
                                                "role:graphics"})
        settings, patcher = _settings(self.folder, keys=("claude",))
        self.addCleanup(patcher.stop)
        settings.choose("plan", "ollama", "qwen3:4b")
        settings.choose("plan", "claude", "claude-opus-5-5")
        claude = {"provider": "claude", "model": "claude-opus-5-5", "endpoint": ""}
        ollama = {"provider": "ollama", "model": "qwen3:4b", "endpoint": PROVIDERS["ollama"].endpoint}
        for task in ("plan", "rank", "role:director", "role:editor", "role:graphics", "vision"):
            self.assertEqual(settings.routed_choice(task, "paid"), claude, task)
            self.assertEqual(settings.routed_choice(task, "mixed"), claude, task)
        self.assertEqual(settings.routed_choice("my-extension", "mixed")["provider"], "local",
                         "Another task keeps its own choice on this PC")
        for task in ("role:captions", "role:audio"):
            self.assertEqual(settings.routed_choice(task, "paid"), claude, task)
            self.assertEqual(settings.routed_choice(task, "mixed"), ollama, f"{task}: simple edits stay local")
        for task in ("plan", "rank", "role:director", "role:captions"):
            self.assertEqual(settings.routed_choice(task, "local"), ollama, f"{task}: Local never leaves the PC")
        self.assertEqual(settings.routed_choice("vision", "local")["provider"], NO_MODEL,
                         "Local vision on an 8 GB laptop: no model (the detectors work)")
        settings.choose("vision", NO_MODEL)
        self.assertEqual(settings.routed_choice("vision", "mixed")["provider"], NO_MODEL, "Vision turned off stays off")

    def test_paid_and_local_sides(self):
        settings, patcher = _settings(self.folder)
        self.addCleanup(patcher.stop)
        self.assertIsNone(settings.paid_choice(), "Nothing paid is connected")
        self.assertEqual(settings.local_choice()["provider"], "local")
        settings.choose("plan", "claude")
        self.assertEqual(settings.paid_choice()["provider"], "claude", "The plan's own paid provider")
        settings.choose("plan", "lmstudio")
        self.assertIsNone(settings.paid_choice(), "A paid provider chosen once, without a key, is not connected")
        self.assertIsNone(settings.routed_choice("plan", "paid"))
        patcher.stop()
        settings, patcher = _settings(self.folder, keys=("gemini",))
        self.addCleanup(patcher.stop)
        self.assertEqual(settings.paid_choice()["provider"], "gemini", "The first paid provider with a key")
        self.assertEqual(settings.routed_choice("plan", "local")["provider"], "lmstudio")

    def test_use_this_every_time(self):
        settings = AISettings(self.folder)
        self.assertIsNone(settings.mode_default())
        settings.set_mode_default("mixed", 2.5)
        self.assertEqual(settings.mode_default(), {"mode": "mixed", "budget_usd": 2.5})
        settings.set_mode_default(None)
        self.assertIsNone(settings.mode_default())
        with self.assertRaises(ai_providers.ProviderError):
            settings.set_mode_default("cheap")


class PriceTests(unittest.TestCase):
    def test_every_paid_default_model_has_a_listed_price(self):
        self.assertEqual(ai_budget.PRICES_CHECKED, "2026-11-12")
        for info in PROVIDERS.values():
            if info.leaves_pc and info.id not in ai_providers.SUBSCRIPTION:
                self.assertIn(info.id, ai_budget.PRICE_SOURCES)
                price, note = ai_budget.price_for(info.id, info.model)
                self.assertGreater(price.output, 0, info.id)
                if info.model in ai_budget.ALIASES:
                    self.assertIn("owner to confirm", note)
                else:
                    self.assertEqual(note, "", info.id)
        self.assertEqual(ai_budget.price_for("claude", "claude-opus-5-5")[0].output, 20.00)
        self.assertEqual(ai_budget.price_for("openai", "gpt-5-mini")[0].input, 0.25)
        self.assertEqual(ai_budget.price_for("ollama", "qwen3:4b")[0].output, 0.0, "This PC costs nothing")
        # Claude (CLI) is paid by the owner's subscription: no price per request, and no note.
        self.assertEqual(ai_budget.price_for("claude_cli", "opus"), (ai_budget.Price(0.0, 0.0), ""))

    def test_an_unlisted_model_is_counted_high_and_said_so(self):
        price, note = ai_budget.price_for("openai", "gpt-9-turbo")
        self.assertEqual((price.input, price.output), (30.00, 180.00), "The provider's highest listed price")
        self.assertIn("not in Cutroom's price table", note)
        self.assertEqual(ai_budget.price_for("claude", "claude-opus-4-6-20260101")[1], "", "A dated snapshot")

    def test_costs(self):
        self.assertAlmostEqual(ai_budget.cost("claude", "claude-opus-5-5", 1_000_000, 1_000_000), 24.0)
        self.assertAlmostEqual(ai_budget.cost("claude", "claude-opus-5-5", 1_000_000, 0, cache_read=1_000_000), 0.20)
        self.assertAlmostEqual(ai_budget.cost("claude", "claude-haiku-5-5", 200_000, 0), 0.10, "The long price")
        self.assertAlmostEqual(ai_budget.price_for("gemini", "gemini-3.8-flash", "2027-02-01")[0].input, 1.50)
        self.assertEqual(ai_budget.usd(0.0042), "$0.004")
        self.assertEqual(ai_budget.usd(1), "$1.00")

    def test_the_estimate_counts_high(self):
        self.assertEqual(ai_budget.count_tokens("a" * 300), 100)
        self.assertEqual(ai_budget.count_tokens("سلام علیکم"), 10, "Urdu: a token a character (and the space)")
        guess = ai_budget.estimate("claude", "claude-opus-5-5", "s" * 30, "p" * 3000, {"type": "object"},
                                   images=["a.jpg"])
        self.assertEqual(guess.input_tokens, 10 + 1000 + ai_budget.count_tokens('{"type": "object"}')
                         + ai_budget.REQUEST_TOKENS + ai_budget.IMAGE_TOKENS)
        self.assertEqual(guess.most_output, ai_providers.PAID_OUTPUT_CAP)
        self.assertAlmostEqual(guess.most_usd, (guess.input_tokens * 4 + 16000 * 20) / 1_000_000)
        self.assertLess(guess.likely_usd, guess.most_usd)
        self.assertIn("at most", guess.words())

    def test_the_prices_come_from_the_dated_model_table(self):
        import model_catalog
        row = model_catalog.find("gemini-3.8-flash", "gemini")
        price = ai_budget.PRICES["gemini"]["gemini-3.8-flash"]
        self.assertEqual((price.input, price.output, price.later), (row.input, row.output, ("2027-01-01", 1.5, 7.5)))
        self.assertIs(ai_budget.ALIASES, model_catalog.ALIASES)
        self.assertNotIn("gemini-nano-banana-2.1", ai_budget.PRICES["gemini"], "A picture is not billed by tokens")
        self.assertEqual(dict(ai_budget.PRICES["gemini"]["gemini-3.8-flash-tts"].units)["audio_hour"], 0.81)
        self.assertEqual(ai_budget.price_for("gemini", "gemini-4-carbon", "2026-12-01")[0].output, 20.00)

    def test_a_retired_model_is_counted_as_its_replacement_and_said_so(self):
        price, note = ai_budget.price_for("gemini", "gemini-2.5-flash-preview-tts", "2026-11-20")
        self.assertEqual((price.input, price.output), (0.50, 9.00), "gemini-3.8-flash-tts's price")
        self.assertIn("stopped working on 17 November 2026", note)
        self.assertIn("gemini-3.8-flash-tts", note)

    def test_unit_prices_beside_token_prices(self):
        self.assertEqual(ai_budget.unit_price("gemini", "gemini-nano-banana-2.1", "image", "2026-11-13"), (0.034, ""))
        self.assertAlmostEqual(ai_budget.unit_cost("gemini", "gemini-omni-1.2-flash", "second", 6, "2026-11-13"),
                               0.42)
        self.assertAlmostEqual(ai_budget.unit_cost("elevenlabs", "eleven_v3", "1k_chars", 12.5), 1.00)
        self.assertEqual(ai_budget.unit_price("gemini", "gemini-3.8-flash-tts", "audio_hour", "2027-01-02")[0], 1.62)
        value, note = ai_budget.unit_price("gemini", "imagen-4.0-generate-001", "image", "2026-11-13")
        self.assertEqual(value, 0.034, "Imagen 4 is counted as Nano Banana 2.1")
        self.assertIn("stopped working on 17 August 2026", note)
        value, note = ai_budget.unit_price("gemini", "gemini-9-image", "image", "2026-11-13")
        self.assertEqual(value, 0.134, "Unknown: the highest picture price Google lists")
        self.assertIn("no price for a picture", note)
        self.assertEqual(ai_budget.unit_price("ollama", "anything", "image"), (0.0, ""), "This PC costs nothing")
        with self.assertRaises(ValueError):
            ai_budget.unit_price("gemini", "gemini-nano-banana-2.1", "litre")
        guess = ai_budget.estimate_units("gemini", "gemini-omni-1.2-flash", "second", 6, when="2026-11-13")
        self.assertAlmostEqual(guess.likely_usd, 0.42)
        self.assertEqual(guess.likely_usd, guess.most_usd, "Unit work is known exactly")
        self.assertIn("6 x a second of video", guess.words())

    def test_paid_requests_carry_the_longest_answer_the_budget_counts(self):
        sent = []

        def fake(url, *, body=None, headers=None, timeout=300):
            sent.append(body)
            if "generativelanguage" in url:
                return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}],
                        "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 2,
                                          "cachedContentTokenCount": 4}}
            return {"choices": [{"message": {"content": "{}"}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2,
                              "prompt_tokens_details": {"cached_tokens": 3}}}
        with mock.patch.object(ai_providers, "_request", side_effect=fake):
            openai = ai_providers.make("openai", key="k")
            openai.complete_json("s", "p", {"type": "object"})
            self.assertEqual(openai.last_usage, {"input": 10, "output": 2, "cache_read": 3})
            gemini = ai_providers.make("gemini", key="k")
            gemini.complete_json("s", "p", {"type": "object"})
            self.assertEqual(gemini.last_usage["cache_read"], 4)
            ai_providers.make("lmstudio", model="m").complete_json("s", "p", {})
        self.assertEqual(sent[0]["max_completion_tokens"], ai_providers.PAID_OUTPUT_CAP)
        self.assertEqual(sent[1]["generationConfig"]["maxOutputTokens"], ai_providers.PAID_OUTPUT_CAP)
        self.assertNotIn("max_completion_tokens", sent[2], "A server on this PC is not capped")


class LedgerAndGuardTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.ledger = VideoLedger(self.data)

    def test_the_ledger_is_per_video_in_the_data_folder(self):
        self.assertEqual(self.ledger.read("p1")["mode"], None)
        self.ledger.set_mode("p1", "mixed", 2.0, name="Talk")
        self.ledger.record("p1", {"usd": 0.25, "provider": "claude"})
        self.ledger.record("p1", {"usd": 0.5, "provider": "claude"})
        again = VideoLedger(self.data).read("p1")
        self.assertEqual((again["mode"], again["budget_usd"], again["spent_usd"]), ("mixed", 2.0, 0.75))
        self.assertTrue((self.data / "ai" / "budgets" / "p1.json").is_file())
        self.assertEqual(self.ledger.read("p2")["spent_usd"], 0.0, "Another video has its own")
        self.assertIn("$0.75 of its $2.00 budget (2 paid requests)", self.ledger.summary("p1"))
        with self.assertRaises(ValueError):
            self.ledger.set_mode("p1", "free")
        self.ledger.set_mode("../x", "paid")
        self.assertEqual(len(list((self.data / "ai" / "budgets").glob("id-*.json"))), 1, "An odd id is hashed")

    def test_the_ledger_keeps_the_title_and_caption_languages_beside_the_mode(self):
        # R14: asked with the mode, kept per video; an old file (version 1, no languages) loads with none chosen.
        folder = self.data / "ai" / "budgets"
        folder.mkdir(parents=True)
        (folder / "old.json").write_text(json.dumps({"mode": "paid", "budget_usd": 3.0, "spent_usd": 0.5,
                                                     "requests": []}), encoding="utf-8")
        old = self.ledger.read("old")
        self.assertEqual((old["mode"], old["spent_usd"], old["title_languages"], old["caption_languages"]),
                         ("paid", 0.5, None, None))
        self.assertEqual(self.ledger.languages("old"), {"title": ["ur", "en"], "caption": ["ur", "en"],
                                                        "chosen": False})
        self.assertEqual(self.ledger.languages("old", "en")["title"], ["en", "ur"], "The spoken language first")
        self.ledger.set_mode("v", "mixed", 2.0, languages={"title": ["ur", "en", "ur"], "caption": ["en"]})
        self.ledger.record("v", {"usd": 0.25, "provider": "claude"})
        again = VideoLedger(self.data)
        self.assertEqual(again.languages("v"), {"title": ["ur", "en"], "caption": ["en"], "chosen": True})
        self.assertEqual(json.loads((folder / "v.json").read_text(encoding="utf-8"))["version"],
                         ai_budget.LEDGER_VERSION)
        self.ledger.set_mode("v", "local")
        self.ledger.set_languages("v", captions=["ar", "ur"])
        self.assertEqual(again.languages("v"), {"title": ["ur", "en"], "caption": ["ar", "ur"], "chosen": True},
                         "A later mode change keeps the languages; None keeps a kind as it is")
        self.assertEqual(again.read("v")["spent_usd"], 0.25)
        self.assertEqual(self.ledger.languages_summary("v"), "Titles in Urdu and English; captions in Arabic and "
                                                             "Urdu.")
        self.assertIn("Not chosen yet", self.ledger.languages_summary("new"))
        for wrong in (["hi"], [], "xx", {"title": ["ur"]}):
            with self.assertRaises(ValueError):
                self.ledger.set_languages("v", captions=wrong)
        with self.assertRaises(ValueError):
            self.ledger.set_mode("v", "paid", languages={"titles": ["ur"]})
        self.assertEqual(again.languages("v")["caption"], ["ar", "ur"], "A refused change keeps the old one")
        data = json.loads((folder / "v.json").read_text(encoding="utf-8"))
        (folder / "v.json").write_text(json.dumps({**data, "caption_languages": ["xx"]}), encoding="utf-8")
        self.assertEqual(self.ledger.languages("v")["caption"], ["ur", "en"], "A damaged entry: asked again")
        self.assertEqual(ai_budget.language_words(["ur", "en", "ar"]), "Urdu, English and Arabic")

    def _guarded(self, model, ask, budget=1.0, *, measured=True):
        self.ledger.set_mode("v", "paid", budget)
        guard = Guard(self.ledger, "v", ask=ask)
        return GuardedProvider(model, guard, "claude", "claude-opus-5-5", "plan")

    def test_within_the_budget_the_real_cost_is_counted(self):
        model = Model({"ok": 1}, usage={"input": 1000, "output": 500, "model": "claude-opus-5-5"})
        provider = self._guarded(model, lambda *args: self.fail("Nothing to ask"))
        self.assertEqual(provider.complete_json("s", "p", {}), {"ok": 1})
        self.assertEqual(provider.id, "scripted", "Everything else is the provider's own")
        data = self.ledger.read("v")
        self.assertAlmostEqual(data["spent_usd"], (1000 * 4 + 500 * 20) / 1_000_000)
        self.assertTrue(data["requests"][-1]["measured"])

    def test_without_usage_the_estimate_is_counted(self):
        model = Model({"summary": "x" * 30})
        provider = self._guarded(model, None)
        provider.complete_json("s", "p", {})
        entry = self.ledger.read("v")["requests"][-1]
        self.assertFalse(entry["measured"])
        self.assertGreater(entry["usd"], 0)

    def test_unit_priced_work_goes_through_the_same_guard(self):
        self.ledger.set_mode("v", "paid", 0.10)
        guard = Guard(self.ledger, "v", ask=None)
        three = ai_budget.estimate_units("gemini", "gemini-nano-banana-2.1", "image", 2, when="2026-11-13")
        guard.before(three)
        self.assertAlmostEqual(guard.after(three, None), 0.068)
        entry = self.ledger.read("v")["requests"][-1]
        self.assertEqual((entry["unit"], entry["amount"], entry["measured"]), ("image", 2, False))
        with self.assertRaises(BudgetStop):
            guard.before(three)  # 0.068 spent + 0.068 would pass 0.10: stopped before anything is sent.

    def test_before_the_budget_it_stops_and_asks(self):
        asked = []

        def answer(choice, value=None):
            def ask(guess, spent, budget):
                asked.append((guess.most_usd, spent, budget))
                return choice, value
            return ask
        # Cancel: nothing is sent.
        model = Model({"ok": 1})
        provider = self._guarded(model, answer("cancel"), budget=0.05)
        with self.assertRaises(BudgetStop) as stop:
            provider.complete_json("s", "p", {})
        self.assertEqual((stop.exception.decision, model.sent), ("cancel", []))
        self.assertEqual(asked[0][1:], (0.0, 0.05))
        self.assertGreater(asked[0][0], 0.05)
        with self.assertRaises(BudgetStop):
            provider.complete_json("s", "p", {})  # The same job: stopped at once, not asked again.
        self.assertEqual(len(asked), 1)
        # Approve this one: sent, the budget unchanged.
        model = Model({"ok": 1})
        self._guarded(model, answer("once"), budget=0.05).complete_json("s", "p", {})
        self.assertEqual((len(model.sent), self.ledger.read("v")["budget_usd"]), (1, 0.05))
        # Raise the budget: kept, then sent.
        model = Model({"ok": 1})
        self._guarded(model, answer("raise", 5.0), budget=0.05).complete_json("s", "p", {})
        self.assertEqual((len(model.sent), self.ledger.read("v")["budget_usd"]), (1, 5.0))
        # Switch to Local: nothing sent, the video is Local from now on.
        model = Model({"ok": 1})
        with self.assertRaises(BudgetStop) as stop:
            self._guarded(model, answer("local"), budget=0.05).complete_json("s", "p", {})
        self.assertEqual((stop.exception.decision, model.sent), ("local", []))
        self.assertEqual(self.ledger.read("v")["mode"], "local")
        # Nobody to ask (a background job): it stops.
        model = Model({"ok": 1})
        with self.assertRaises(BudgetStop) as stop:
            self._guarded(model, None, budget=0.05).complete_json("s", "p", {})
        self.assertEqual((stop.exception.decision, model.sent), ("paused", []))
        self.assertIsInstance(stop.exception, InterruptedError, "A job ends as stopped, not as a model failure")


def _wait(app, condition, seconds=60):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class WindowTests(unittest.TestCase):
    """The question once per video, the routing and the budget stop in the window (a scripted model)."""

    @classmethod
    def setUpClass(cls):
        from media_engine import discover_tools
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-budget-"))
        cls.talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2",
                        "-f", "lavfi", "-i", "sine=frequency=300:duration=2", "-c:v", "libx264", "-preset",
                        "ultrafast", "-c:a", "aac", "-shortest", str(cls.talk)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)

    def setUp(self):
        hardware = mock.patch.object(ai_providers, "_pc_check", return_value=dict(SMALL_PC))
        hardware.start()
        self.addCleanup(hardware.stop)

    def _window(self, name="Talk"):
        import main_window
        import uuid
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}", offer_recovery=False)
        window._error = mock.Mock()
        window.auto_edit.set_team(False)  # One planner: one request per plan.
        self._project(window, name)
        self.addCleanup(self._close, window)
        return window

    def _project(self, window, name):
        from media_engine import probe_media
        from project import Editor, Project
        editor = Editor(Project.new(name))
        source = editor.add_source(probe_media(self.talk))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=2000)
        # A word goal needs the talk's words: without a transcript Plan refuses before any model (audit item 4).
        editor.set_source_transcript(source, [[0, 1500, "Assalamu alaikum, and welcome."]])
        window.editor.reset(editor.project, saved=True)
        window._refresh()

    def _close(self, window):
        window.editor.mark_saved()
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def _plan(self, window, model, **patches):
        controller = window.auto_edit
        provider = patches.pop("provider", None) or mock.Mock(return_value=model)
        with mock.patch.object(controller.settings, "provider", provider), \
                mock.patch("auto_edit_window.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            controller.plan("captions")
            self.assertTrue(_wait(self.app, lambda: controller.job is None))
        return provider

    def test_asked_once_per_video_and_the_paid_request_is_counted(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "claude")
        controller.settings.record_consent("claude")
        project_id = window.editor.project.id
        with mock.patch("auto_edit_ui.ask_video_mode", return_value=("mixed", 2.0, False)) as asked:
            self._plan(window, Model({"summary": "nothing to do", "steps": []}))
            self._plan(window, Model({"summary": "nothing to do", "steps": []}))
        self.assertEqual(asked.call_count, 1, "Asked at the video's first Auto Edit action only")
        self.assertEqual(asked.call_args[0][1], PROVIDERS["claude"].title)
        record = controller.ledger.read(project_id)
        self.assertEqual((record["mode"], record["budget_usd"]), ("mixed", 2.0))
        self.assertEqual(len(record["requests"]), 2, "Each paid request is counted")
        self.assertGreater(record["spent_usd"], 0)
        self.assertIn("Mixed", window.auto_edit_panel.video_mode.text())
        self.assertIsNone(controller.settings.mode_default())
        self.assertNotIn("budget_usd", json.dumps(window.editor.project.to_dict()), "Not in the project file")
        self.assertTrue((Path(window.data_dir) / "ai" / "budgets" / f"{project_id}.json").is_file())

    def test_use_this_every_time_and_local_never_leaves_the_pc(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")
        controller.settings.choose("plan", "claude")
        # Ollama answers on this PC (13 November: a remembered server that does not answer, with no Cutroom model
        # installed, is asked about instead - tests/test_plan_try_again).
        with mock.patch("auto_edit_ui.ask_video_mode", return_value=("local", 1.0, True)) as asked, \
                mock.patch("ai_providers.server_answers", return_value=True), \
                mock.patch("auto_edit_ui.consent_dialog") as consent:
            provider = self._plan(window, Model({"summary": "nothing to do", "steps": []}))
            self._project(window, "Second video")
            provider = self._plan(window, Model({"summary": "nothing to do", "steps": []}))
        self.assertEqual(asked.call_count, 1, "Use this every time: the second video is not asked")
        consent.assert_not_called()
        self.assertEqual(provider.call_args.kwargs["choice"]["provider"], "ollama", "Local: the model on this PC")
        self.assertEqual(controller.ledger.read(window.editor.project.id)["mode"], "local")
        self.assertEqual(controller.settings.mode_default(), {"mode": "local", "budget_usd": 1.0})

    def test_with_no_paid_ai_connected_nothing_is_asked(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")
        with mock.patch("auto_edit_ui.ask_video_mode") as asked:
            self._plan(window, Model({"summary": "nothing to do", "steps": []}))
        asked.assert_not_called()
        self.assertIsNone(controller.ledger.read(window.editor.project.id)["mode"], "Asked once a key is added")

    def test_the_plan_stops_before_the_budget_and_asks_on_the_window(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "claude")
        controller.settings.record_consent("claude")
        controller.ledger.set_mode(window.editor.project.id, "paid", 0.05)
        before = window.editor.project.to_dict()
        model = Model({"summary": "nothing to do", "steps": []})
        with mock.patch("auto_edit_ui.ask_over_budget", return_value=("cancel", None)) as asked:
            self._plan(window, model)
        self.assertEqual(asked.call_count, 1)
        estimate, spent, budget = asked.call_args[0][1:]
        self.assertEqual((estimate.provider, spent, budget), ("claude", 0.0, 0.05))
        self.assertEqual(model.sent, [], "Nothing was sent")
        self.assertEqual(window.editor.project.to_dict(), before)
        self.assertIn("stopped at this video's budget of $0.05", window.statusBar().currentMessage())
        window._error.assert_not_called()
        with mock.patch("auto_edit_ui.ask_over_budget", return_value=("once", None)):
            self._plan(window, model)
        self.assertEqual(len(model.sent), 1, "Approved: this one request was sent")
        self.assertIn("proposed no changes", window.statusBar().currentMessage())

    def test_mixed_team_members_plan_on_their_side(self):
        window = self._window()
        controller = window.auto_edit
        controller.settings.choose("plan", "ollama", "qwen3:4b")
        controller.settings.choose("plan", "claude")
        controller.ledger.set_mode(window.editor.project.id, "mixed", 1.0)
        made = []

        def provider(task="plan", choice=None):
            made.append((task, (choice or controller.settings.choice(task))["provider"]))
            return Model()
        import ai_local
        with mock.patch.object(controller.settings, "provider", side_effect=provider), \
                mock.patch.object(controller, "_consent", return_value=True), \
                mock.patch.object(ai_local, "installed", return_value={"model_key": "x"}):
            members = controller.team_providers()
        self.assertEqual(sorted(members), ["audio", "captions"], "The other members share the paid planner")
        self.assertEqual(made, [("role:captions", "ollama")], "Captions and Audio share the model on this PC")
        self.assertIs(members["captions"], members["audio"])

    def test_model_settings_show_the_video_mode_budget_and_spending(self):
        from auto_edit_ui import ModelSettingsDialog
        window = self._window()
        controller = window.auto_edit
        project_id = window.editor.project.id
        controller.settings.choose("plan", "ollama", "qwen3:4b")
        controller.ledger.set_mode(project_id, "mixed", 3.0)
        controller.ledger.record(project_id, {"usd": 0.42, "provider": "claude"})
        dialog = ModelSettingsDialog(controller.settings, window, video={
            "ledger": controller.ledger, "project_id": project_id, "name": "Talk"})
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.advanced_values(), ("mixed", 3.0, False))
        self.assertIn("$0.42 of its $3.00 budget", dialog.spent.text())
        dialog.mode.setCurrentIndex(dialog.mode.findData("paid"))
        dialog.budget.setValue(4.5)
        dialog.every_time.setChecked(True)
        dialog._save()
        record = controller.ledger.read(project_id)
        self.assertEqual((record["mode"], record["budget_usd"]), ("paid", 4.5))
        self.assertEqual(controller.settings.mode_default(), {"mode": "paid", "budget_usd": 4.5})

    def test_the_video_mode_dialog(self):
        from auto_edit_ui import VideoModeDialog
        dialog = VideoModeDialog(None, None)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.mode(), "local", "Nothing paid connected: only Local")
        self.assertFalse(dialog.buttons["paid"].isEnabled())
        self.assertFalse(dialog.budget.isEnabled())
        dialog = VideoModeDialog("Claude (Anthropic, your API key)", None)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.values(), ("mixed", 1.0, False))
        self.assertTrue(dialog.budget.isEnabled())
        self.assertIsNone(dialog.languages(), "No languages given: the question does not ask them")

    def test_the_same_question_asks_the_title_and_caption_languages(self):
        # R14: the languages of titles and captions are asked at the start of each video, with the mode.
        from auto_edit_ui import VideoModeDialog, ask_video_mode
        dialog = VideoModeDialog("Claude (Anthropic, your API key)", None,
                                 languages={"title": ["ur", "en"], "caption": ["ur", "en"]})
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.languages(), {"title": ["ur", "en"], "caption": ["ur", "en"]})
        self.assertFalse(dialog.title_languages.boxes["ar"].isChecked())
        dialog.caption_languages.boxes["ur"].setChecked(False)
        dialog.caption_languages.boxes["ar"].setChecked(True)
        dialog.title_languages.boxes["en"].setChecked(False)
        dialog.title_languages.boxes["ur"].setChecked(False)
        self.assertTrue(dialog.title_languages.boxes["ur"].isChecked(), "The last language cannot be unticked")
        self.assertEqual(dialog.languages(), {"title": ["ur"], "caption": ["en", "ar"]}, "In the order ticked")
        with mock.patch.object(VideoModeDialog, "exec", return_value=1):
            answer = ask_video_mode(None, "Claude", 2.0, languages={"title": ["en"], "caption": ["ur", "en"]})
            self.assertEqual(answer, ("mixed", 2.0, False, {"title": ["en"], "caption": ["ur", "en"]}))
            self.assertEqual(ask_video_mode(None, "Claude", 2.0), ("mixed", 2.0, False), "The old answer unchanged")
        with mock.patch.object(VideoModeDialog, "exec", return_value=0):
            self.assertIsNone(ask_video_mode(None, "Claude", languages={"title": ["ur"], "caption": ["ur"]}))

    def test_model_settings_change_the_video_languages_later(self):
        from auto_edit_ui import ModelSettingsDialog
        window = self._window()
        controller = window.auto_edit
        project_id = window.editor.project.id
        controller.settings.choose("plan", "ollama", "qwen3:4b")

        def dialog_for(spoken=None):
            dialog = ModelSettingsDialog(controller.settings, window, video={
                "ledger": controller.ledger, "project_id": project_id, "name": "Talk", "spoken": spoken})
            self.addCleanup(dialog.deleteLater)
            return dialog
        dialog = dialog_for("en")
        self.assertEqual(dialog.advanced_languages(), {"title": ["en", "ur"], "caption": ["en", "ur"]},
                         "Not chosen yet: the spoken language, then Urdu and English")
        dialog._save()
        self.assertIsNone(controller.ledger.read(project_id)["title_languages"],
                          "Nothing changed: the languages keep following the spoken language")
        dialog = dialog_for()
        dialog.title_languages.boxes["ar"].setChecked(True)
        dialog.caption_languages.boxes["en"].setChecked(False)
        dialog._save()
        self.assertEqual(controller.ledger.languages(project_id),
                         {"title": ["ur", "en", "ar"], "caption": ["ur"], "chosen": True})
        self.assertIsNone(controller.ledger.read(project_id)["mode"], "The mode still waits for its question")
        self.assertEqual(dialog_for().advanced_languages(), {"title": ["ur", "en", "ar"], "caption": ["ur"]})
        empty = ModelSettingsDialog(controller.settings, window)
        self.addCleanup(empty.deleteLater)
        self.assertFalse(empty.title_languages.isEnabled(), "No open video: nothing to change")


if __name__ == "__main__":
    unittest.main()
