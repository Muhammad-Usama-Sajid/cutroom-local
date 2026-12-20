"""connections: the registry of paid add-ons (every paid feature names a free path), status, Connect / Test /
Disconnect with a fake network, the month's spending, and keys kept out of projects, logs and crash reports.

No network: Test uses a fake transport. Keys are kept in a temporary data folder (secret_store's file fallback;
a test folder never uses the owner's Credential Manager)."""

import json
import logging
import os
from pathlib import Path
import tempfile
import time
import unittest
import zipfile

import ai_budget
import ai_providers
import connections
import crash_report
import model_catalog
from project import Project
import project_store

FAKE_KEY = "AIzaSyFAKEconnectionsKey0123456789abc"
INFO = {"app": "Cutroom Local test", "windows": "Windows 11", "python": "3.13", "qt": "6.12", "ffmpeg": "9.0"}


def gemini_transport(works: bool, calls: list | None = None):
    def transport(method, url, headers, body, timeout):
        if calls is not None:
            calls.append((method, url))
        if not works:  # Google answers a wrong key with 400; the message quotes the key back.
            return 400, json.dumps({"error": {"code": 400, "status": "INVALID_ARGUMENT",
                                              "message": f"API key not valid: {FAKE_KEY}",
                                              "details": [{"reason": "API_KEY_INVALID"}]}})
        if method == "GET":
            return 200, json.dumps({"models": [{"name": "models/gemini-flash-latest",
                                                "supportedGenerationMethods": ["generateContent"]}]})
        return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": "OK"}]}}]})
    return transport


class RegistryTests(unittest.TestCase):
    def test_the_registry_has_no_problems(self):
        self.assertEqual(connections.check_registry(), [])

    def test_every_paid_feature_names_a_free_fallback(self):
        for item in connections.SERVICES:
            with self.subTest(item.id):
                self.assertTrue(item.fallback.strip())
                self.assertTrue(item.leaves.strip(), "what leaves the PC is said")
                self.assertTrue(item.purpose.strip())
                self.assertTrue(item.features)
                for feature in item.features:
                    self.assertTrue(feature.name.strip() and feature.free.strip())

    def test_groups_and_live_services(self):
        self.assertEqual([title for title, _items in connections.by_group()],
                         ["Plans and vision", "Transcription", "Voice", "Translation", "Backup"])
        self.assertTrue(all(items for _title, items in connections.by_group()), "every group has a service")
        live = sorted(item.id for item in connections.SERVICES if item.live)
        self.assertEqual(live, ["claude", "gemini", "openai"], "only what Cutroom already calls can be connected")
        for item in connections.SERVICES:
            if not item.live:
                self.assertTrue(item.coming)
                self.assertEqual(item.provider, "", "a coming service takes no key")
        for wanted in ("openrouter", "groq", "deepgram", "elevenlabs", "azure_speech", "deepl", "backblaze_b2"):
            self.assertIn(wanted, connections.BY_ID, "report 07's recommendations are listed")

    def test_price_lines_come_from_the_dated_tables(self):
        gemini = connections.price_line(connections.BY_ID["gemini"], today="2026-11-13")
        self.assertIn("$0.75", gemini)
        self.assertIn("1 January 2027", gemini, "the announced doubling is said")
        self.assertIn("read 13 November 2026", gemini)
        later = connections.price_line(connections.BY_ID["gemini"], today="2027-02-01")
        self.assertIn("$1.50", later, "the later price applies from its date")
        groq = connections.price_line(connections.BY_ID["groq"], today="2026-11-13")
        value = model_catalog.price("whisper-large-v3-turbo", "audio_hour", "2026-11-13", "groq")
        self.assertIn(ai_budget.usd(value), groq)
        self.assertIn("an hour of audio", groq)
        self.assertIn("read 13 November 2026", connections.price_line(connections.BY_ID["deepl"]))
        for item in connections.SERVICES:
            self.assertTrue(connections.price_source(item).startswith("https://"), item.id)

    def test_unknown_service(self):
        with self.assertRaises(connections.ConnectionsError):
            connections.service("nope")


class ConnectionStateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.settings = ai_providers.AISettings(self.data)
        self.connections = connections.Connections(self.data, self.settings)

    def test_not_connected_then_connected_then_failed_then_disconnected(self):
        status = self.connections.status("gemini")
        self.assertEqual(status.state, connections.NOT_CONNECTED)
        self.assertIn("free path", status.words)
        words = self.connections.connect("gemini", FAKE_KEY)
        self.assertNotIn(FAKE_KEY, words)
        self.assertIn("...", words, "only the key's last four characters")
        self.assertEqual(self.settings.key("gemini"), FAKE_KEY, "the same key Model Settings uses")
        self.assertEqual(self.connections.status("gemini").state, connections.CONNECTED)
        calls = []
        self.connections.transport = gemini_transport(False, calls)
        result = self.connections.test("gemini")
        self.assertFalse(result.works)
        self.assertEqual(result.kind, "wrong_key")
        self.assertNotIn(FAKE_KEY, result.message)
        self.assertEqual(len(calls), 1, "one request: the model list")
        self.assertEqual(self.connections.status("gemini").state, connections.KEY_FAILED)
        self.connections.transport = gemini_transport(True)
        self.assertTrue(self.connections.test("gemini").works)
        status = self.connections.status("gemini")
        self.assertEqual(status.state, connections.CONNECTED)
        self.assertIn("worked", status.words)
        self.connections.disconnect("gemini")
        self.assertEqual(self.settings.key("gemini"), "")
        self.assertEqual(self.connections.status("gemini").state, connections.NOT_CONNECTED)
        self.assertEqual(self.connections.last_test("gemini"), {}, "a new key starts without the old test")

    def test_a_network_failure_is_not_a_failed_key(self):
        self.connections.connect("gemini", FAKE_KEY)

        def offline(*_args):
            raise OSError("no route")
        self.connections.transport = offline
        result = self.connections.test("gemini")
        self.assertEqual(result.kind, "no_network")
        self.assertEqual(self.connections.status("gemini").state, connections.CONNECTED)

    def test_coming_services_take_no_key(self):
        self.assertEqual(self.connections.status("groq").state, connections.COMING)
        with self.assertRaises(connections.ConnectionsError):
            self.connections.connect("groq", "gsk_FAKE0123456789abcdefgh")
        self.assertEqual(self.connections.test("deepl").kind, "coming")

    def test_test_without_a_key_sends_nothing(self):
        calls = []
        self.connections.transport = gemini_transport(True, calls)
        result = self.connections.test("gemini")
        self.assertEqual(result.kind, "not_sent")
        self.assertEqual(calls, [])

    def test_bad_keys_are_not_kept(self):
        for key in ("", "two words", "x" * 600):
            with self.assertRaises(connections.ConnectionsError):
                self.connections.connect("gemini", key)
        with self.assertRaises(connections.ConnectionsError) as caught:
            self.connections.connect("claude", "sk-ant-oat01-FAKEsignInToken0123456789")
        self.assertIn("sign-in token", str(caught.exception))
        self.assertNotIn("sk-ant-oat01-FAKEsignInToken0123456789", str(caught.exception))
        self.assertEqual(self.settings.key("claude"), "")

    def test_over_budget_for_the_open_video(self):
        self.connections.connect("gemini", FAKE_KEY)
        self.settings.choose("plan", "gemini", "gemini-3.8-flash")
        self.connections.ledger.set_mode("video-1", "paid", 0.10)
        self.connections.ledger.record("video-1", {"usd": 0.12, "provider": "gemini", "model": "gemini-3.8-flash",
                                                   "task": "plan"})
        status = self.connections.status("gemini", "video-1")
        self.assertEqual(status.state, connections.OVER_BUDGET)
        self.assertIn("$0.12 of $0.10", status.words)
        self.assertEqual(self.connections.status("gemini", "video-2").state, connections.CONNECTED)
        self.assertEqual(self.connections.status("gemini").state, connections.CONNECTED)

    def test_month_spent_from_the_ledgers(self):
        month = time.strftime("%Y-%m")
        self.connections.ledger.record("a", {"usd": 0.25, "provider": "gemini"})
        self.connections.ledger.record("b", {"usd": 0.5, "provider": "claude"})
        self.connections.ledger.record("b", {"usd": 0.125, "provider": "gemini"})
        path = self.connections.ledger.folder / "a.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["requests"].append({"at": "2020-01-01 10:00:00", "usd": 9.0, "provider": "gemini"})
        path.write_text(json.dumps(data), encoding="utf-8")
        spent = self.connections.month_spent(month)
        self.assertAlmostEqual(spent["gemini"], 0.375)
        self.assertAlmostEqual(spent["claude"], 0.5)
        self.assertEqual(self.connections.spent_words("gemini", month), "Spent this month: $0.38.")
        self.assertEqual(connections.Connections(Path(self.data) / "empty", self.settings).month_spent(), {})

    def test_asset_hub_key_noticed_by_name_only(self):
        self.assertFalse(self.connections.asset_hub_own_gemini_key())
        folder = self.data / "extensions-data" / "asset-hub"
        folder.mkdir(parents=True)
        (folder / "secrets.json").write_text(json.dumps({"gemini": "ENCRYPTED"}), encoding="utf-8")
        self.assertTrue(self.connections.asset_hub_own_gemini_key())


class KeysStayOutTests(unittest.TestCase):
    """The key is never in a project, the connections file, a log line or a crash report."""

    def test_nothing_written_holds_the_key(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder) / "data"
            (data / "crashes").mkdir(parents=True)
            settings = ai_providers.AISettings(data)
            links = connections.Connections(data, settings, transport=gemini_transport(False))
            with self.assertLogs("cutroom", level=logging.DEBUG) as logs:
                logging.getLogger("cutroom").debug("start")
                links.connect("gemini", FAKE_KEY)
                links.test("gemini")
                links.transport = gemini_transport(True)
                links.test("gemini")
            self.assertNotIn(FAKE_KEY, "\n".join(logs.output))
            project = Project(name="Talk")
            project_store.save_project(project, Path(folder) / "talk.cutroom")
            (data / "cutroom.log").write_text("\n".join(logs.output) + "\n", encoding="utf-8")
            report = crash_report.collect(data, project=project, info=INFO)
            target = crash_report.save_zip(report, Path(folder) / "reports")
            with zipfile.ZipFile(target) as bundle:
                packed = b"".join(bundle.read(name) for name in bundle.namelist())
            self.assertNotIn(FAKE_KEY.encode(), packed)
            for path in Path(folder).rglob("*"):
                if path.is_file() and path.suffix != ".zip":
                    self.assertNotIn(FAKE_KEY.encode(), path.read_bytes(), str(path))
            self.assertEqual(settings.key("gemini"), FAKE_KEY, "while the key is still kept (encrypted)")


class SanitizerTests(unittest.TestCase):
    """crash_report.scrub removes the key shapes of every service on the Connections page (fake keys)."""

    FAKE_KEYS = {
        "Anthropic": "sk-ant-api03-" + "A1b2" * 20,
        "OpenAI": "sk-proj-" + "Z9y8" * 12,
        "OpenRouter": "sk-or-v1-" + "0123456789abcdef" * 4,
        "Gemini": "AIzaSy" + "D3m0K3y" * 5,
        "Groq": "gsk_" + "Q1w2E3r4" * 6,
        "Replicate": "r8_" + "Ab3" * 12,
        "ElevenLabs": "sk_" + "a1b2c3d4" * 6,
        "ElevenLabs old": "0a1b2c3d" * 4,
        "Deepgram": "1f2e3d4c5b6a" * 3 + "7788",
        "Azure Speech": "9f8e7d6c5b4a39281706f5e4d3c2b1a0",
        "DeepL Free": "1a2b3c4d-5e6f-7a8b-9c0d-1e2f3a4b5c6d:fx",
        "fal": "1a2b3c4d-5e6f-7a8b-9c0d-1e2f3a4b5c6d:" + "0f1e2d3c4b5a69788796a5b4c3d2e1f0",
        "Backblaze B2 key": "K005" + "AbCdEfGhIjKlMnOpQrStUvWxYz0",
        "Backblaze B2 key id": "005" + "1a2b3c4d5e6f7a8b9c0d1e",
    }

    def test_every_key_shape_is_removed(self):
        for name, key in self.FAKE_KEYS.items():
            with self.subTest(name):
                for line in (f"request failed with {key} in it", f"({key})", f"'{key}'"):
                    cleaned = crash_report.scrub(line)
                    self.assertNotIn(key, cleaned)
                    for piece in (key[:12], key[-12:]):
                        self.assertNotIn(piece, cleaned, "no long piece stays either")

    def test_ordinary_lines_stay(self):
        for line in ("Rendered 1234 frames of clip 7 in 12.5 s", "task_queue started", "Track V1, 30 fps",
                     "a 12-character name: abcdefabcdef"):
            self.assertEqual(crash_report.scrub(line), line)


if __name__ == "__main__":
    unittest.main()
