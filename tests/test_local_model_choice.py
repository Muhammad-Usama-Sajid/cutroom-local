"""Cutroom's own local model in Model Settings, and a Local video that remembered another program's server (the
owner's screenshot of 13 November).

- The Model Settings dialog does not ask Cutroom's own model server while the dialog is open (it runs only while a
  plan needs it, so the answer could only be "could not reach"): Test Connection says which model is installed and
  that it starts by itself; the Model box shows the installed model; Save works without a typed model name.
- The install is read only from the data folder the window configured (ai_local.configure); a dialog shown before
  that reads nothing (and says no model is installed).
- A Local video whose plan provider is paid plans with the last local provider chosen; when that is Ollama / LM
  Studio / another server that does not answer and Cutroom's own model is installed, Cutroom's own plans instead,
  with a sentence that says why. A server the owner chose for plans himself is never replaced.
No network: the probe is replaced, or refused by a fake opener.
"""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import urllib.error

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import ai_local
import ai_providers
from ai_providers import AISettings, PROVIDERS, prefer_installed_local, server_answers

GEMINI = {"provider": "gemini", "model": "gemini-flash-latest", "endpoint": ""}
OLLAMA = {"provider": "ollama", "model": "qwen3:4b", "endpoint": PROVIDERS["ollama"].endpoint}
OWN = {"provider": "local", "model": "", "endpoint": PROVIDERS["local"].endpoint}


def fake_install(folder: Path, key="qwen3-4b") -> Path:
    """A local.json whose server and model files exist (empty files: nothing is run)."""
    ai = folder / "ai"
    ai.mkdir(parents=True)
    (ai / "llama-server.exe").write_bytes(b"")
    (ai / "model.gguf").write_bytes(b"")
    (ai / "local.json").write_text(json.dumps({"server": str(ai / "llama-server.exe"), "model": str(ai / "model.gguf"),
                                               "model_key": key, "context": 8192, "build": "cpu"}), encoding="utf-8")
    return ai


class RoutingTests(unittest.TestCase):
    def test_a_remembered_server_that_does_not_answer_gives_way_to_cutrooms_own_installed_model(self):
        choice, note = prefer_installed_local(GEMINI, OLLAMA, installed=True, answers=lambda choice: False)
        self.assertEqual(choice["provider"], "local")
        self.assertEqual(note, "Ollama (installed separately) is not running on this PC, so Cutroom's own local model "
                               "plans this video.")

    def test_otherwise_the_choice_stays(self):
        self.assertEqual(prefer_installed_local(GEMINI, OLLAMA, installed=True, answers=lambda c: True), (OLLAMA, ""))
        self.assertEqual(prefer_installed_local(GEMINI, OLLAMA, installed=False, answers=lambda c: False),
                         (OLLAMA, ""), "Without Cutroom's own model the plan's own error says what is wrong")
        self.assertEqual(prefer_installed_local(OLLAMA, OLLAMA, installed=True, answers=lambda c: False),
                         (OLLAMA, ""), "Ollama chosen for plans by the owner is never replaced")
        self.assertEqual(prefer_installed_local(GEMINI, OWN, installed=True, answers=lambda c: False), (OWN, ""))

    def test_the_whole_route_for_a_local_video(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = AISettings(folder)
            settings.choose("plan", "ollama", "qwen3:4b")  # Chosen once, long ago: remembered as the local side.
            settings.choose("plan", "gemini", "gemini-flash-latest")
            routed = settings.routed_choice("plan", "local")
            self.assertEqual(routed["provider"], "ollama")
            choice, _note = prefer_installed_local(settings.choice("plan"), routed, installed=True,
                                                   answers=lambda c: False)
            self.assertEqual(choice["provider"], "local")

    def test_the_probe_asks_only_this_pc(self):
        refused = urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=refused) as opened:
            self.assertFalse(server_answers(OLLAMA))
        self.assertEqual(opened.call_args[0][0], "http://127.0.0.1:11434/api/tags")
        busy = urllib.error.HTTPError("http://127.0.0.1:1234/v1/models", 401, "no", {}, None)
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=busy):
            self.assertTrue(server_answers({"provider": "lmstudio", "model": "", "endpoint": ""}))
        far = {"provider": "openai_compatible", "model": "m", "endpoint": "http://192.0.2.7:8080/v1"}
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=AssertionError("not asked")):
            self.assertTrue(server_answers(far), "An address that is not on this PC is not asked")


class ModelSettingsLocalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        check = {"memory_gb": 8.0, "adapters": ["Intel UHD Graphics 620"]}
        patcher = mock.patch.object(ai_local, "pc_check", return_value=check)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dialog(self):
        from auto_edit_ui import ModelSettingsDialog
        settings = AISettings(self.root / "settings")
        settings.choose("plan", "local", "")
        dialog = ModelSettingsDialog(settings)
        self.addCleanup(dialog.deleteLater)
        self.sent = []
        dialog.testRequested.connect(lambda *values: self.sent.append(values))
        return dialog, settings

    def test_the_installed_model_is_shown_and_its_server_is_not_asked(self):
        ai = fake_install(self.root)
        with mock.patch.object(ai_local, "_FOLDER", ai):
            dialog, settings = self.dialog()
            self.assertEqual(dialog.test_button.text(), "Test Connection")
            self.assertEqual(dialog.model.currentText(), "qwen3-4b")
            dialog._test()
            self.assertEqual(self.sent, [], "Cutroom's own server is not asked while the dialog is open")
            self.assertIn("Installed: Qwen3 4B (4-bit)", dialog.status.text())
            self.assertIn("starts it by itself when Auto Edit plans", dialog.status.text())
            self.assertNotIn("Could not reach", dialog.status.text())

    def test_save_works_without_a_typed_model_name(self):
        with mock.patch.object(ai_local, "_FOLDER", None):
            dialog, settings = self.dialog()
            dialog.model.setEditText("")
            dialog._save()
            self.assertEqual(dialog.result(), dialog.DialogCode.Accepted)
            self.assertEqual(settings.choice("plan")["provider"], "local")

    def test_before_the_data_folder_is_configured_nothing_is_read(self):
        with mock.patch.object(ai_local, "_FOLDER", None), \
                mock.patch.object(ai_local, "installed", side_effect=AssertionError("read")):
            dialog, _settings = self.dialog()
            dialog._test()
            self.assertIn("No local model is installed yet", dialog.status.text())
            self.assertEqual(dialog.model.currentText(), "")

    def test_a_paid_provider_keeps_test_api_key(self):
        with mock.patch.object(ai_local, "_FOLDER", None):
            dialog, _settings = self.dialog()
            dialog.provider.setCurrentIndex(dialog.provider.findData("gemini"))
            self.assertEqual(dialog.test_button.text(), "Test API Key")
            dialog.provider.setCurrentIndex(dialog.provider.findData("ollama"))
            self.assertEqual(dialog.test_button.text(), "Test Connection")


if __name__ == "__main__":
    unittest.main()
