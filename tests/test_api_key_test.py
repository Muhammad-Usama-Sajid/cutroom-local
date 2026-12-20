"""Auto Edit > Model Settings > Test API Key (owner's question 10, 12 November 2026).

The test runs only when pressed and only with a key: without one it says where a key comes from and asks nothing.
Its answer names the provider; a key that works says so (and that credits are a separate matter), a key that is not
accepted explains that a Claude.ai or ChatGPT subscription is not API access. The key itself never appears in what
the dialog shows. Anthropic's "credit balance too low" answer is put in plain words.
"""

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import ai_local
import ai_providers
from ai_providers import AISettings

SECRET = "sk-ant-test-0123456789"


class TestApiKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, provider):
        from auto_edit_ui import ModelSettingsDialog
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        check = {"memory_gb": 8.0, "adapters": ["Intel UHD Graphics 620"]}
        patcher = mock.patch.object(ai_local, "pc_check", return_value=check)
        patcher.start()
        self.addCleanup(patcher.stop)
        settings = AISettings(folder.name)
        settings.choose("plan", provider, ai_providers.PROVIDERS[provider].model)
        dialog = ModelSettingsDialog(settings)
        self.addCleanup(dialog.deleteLater)
        self.sent = []
        dialog.testRequested.connect(lambda *values: self.sent.append(values))
        return dialog

    def test_the_button_is_named_test_api_key_and_needs_a_key_first(self):
        dialog = self.dialog("claude")
        self.assertEqual(dialog.test_button.text(), "Test API Key")
        dialog.key.setText("")
        dialog._test()
        self.assertEqual(self.sent, [], "Nothing is asked without a key")
        self.assertIn("enter the API key first", dialog.status.text())
        self.assertIn("console.anthropic.com", dialog.status.text())

    def test_a_working_key_names_the_provider_and_never_shows_the_key(self):
        dialog = self.dialog("claude")
        dialog.key.setText(SECRET)
        dialog._test()
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "claude")
        dialog.show_models(["claude-haiku-5-5", "claude-opus-5-5"])
        status = dialog.status.text()
        self.assertTrue(status.startswith("Claude (Anthropic, your API key): the key works"), status)
        self.assertIn("no credits", status)
        self.assertNotIn(SECRET, status)
        self.assertTrue(dialog.test_button.isEnabled())

    def test_a_key_that_is_not_accepted_explains_subscriptions_are_not_api_access(self):
        dialog = self.dialog("openai")
        dialog.key.setText("sk-wrong")
        dialog._test()
        dialog.show_models([], "The key was not accepted (401). Check it in Auto Edit > Model Settings.")
        status = dialog.status.text()
        self.assertIn("OpenAI (your API key): The key was not accepted (401)", status)
        self.assertIn("ChatGPT Plus does not include API use", status)
        self.assertNotIn("sk-wrong", status)

    def test_a_local_server_says_connected_without_key_talk(self):
        dialog = self.dialog("ollama")
        dialog._test()
        self.assertEqual(len(self.sent), 1, "A local server needs no key")
        dialog.show_models(["qwen3:4b"])
        self.assertIn("connected, 1 model(s)", dialog.status.text())

    def test_anthropic_credit_balance_answer_in_plain_words(self):
        import anthropic
        text = "Your credit balance is too low to access the Anthropic API."
        error = anthropic.BadRequestError.__new__(anthropic.BadRequestError)  # As the SDK raises it for a 400.
        Exception.__init__(error, text)
        error.message = text
        message = str(ai_providers._claude_error(anthropic, error))
        self.assertIn("no API credits left", message)
        self.assertIn("console.anthropic.com", message)


if __name__ == "__main__":
    unittest.main()
