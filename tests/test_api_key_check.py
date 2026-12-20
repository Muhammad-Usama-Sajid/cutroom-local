"""Test API Key checked against the owner's decision X10 (and Q9): a minimal request only when the owner presses
the button, the provider named, the key never shown (at most "ending in ...wxyz") and never in a message, a log
line or an exception's text, and plain English for a wrong key, no credit, a rate limit, no network and an account
without API access (a Claude.ai or ChatGPT Plus subscription is not API use) - for Claude, Gemini and OpenAI.

Every answer comes from a fake transport: no network, and the keys are fake. Claude goes through the official SDK
(its own error classes) on an httpx MockTransport fed by the same fake.
"""

import io
import json
import logging
import os
import tempfile
import unittest
from unittest import mock
import urllib.error

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ai_providers
from ai_providers import KeyCheck, check_key, hide_key, key_ending

CLAUDE_KEY = "sk-ant-api03-FAKEc1a2u3d4e5k6e7y8-0123456789abcdefWXYZ"
OPENAI_KEY = "sk-proj-FAKEo1p2e3n4a5i6k7e8y9-0123456789abcdQRST"
GEMINI_KEY = "AIzaFAKEg1e2m3i4n5i6k7e8y9-0123456789LMNO"
KEYS = {"claude": CLAUDE_KEY, "openai": OPENAI_KEY, "gemini": GEMINI_KEY}
OFFLINE = urllib.error.URLError(OSError(11001, "getaddrinfo failed"))

MODEL_LISTS = {
    "claude": {"data": [{"id": "claude-opus-5-5", "type": "model", "display_name": "Claude Opus 5.5",
                         "created_at": "2026-10-01T00:00:00Z"},
                        {"id": "claude-haiku-5-5", "type": "model", "display_name": "Claude Haiku 5.5",
                         "created_at": "2026-10-01T00:00:00Z"}],
               "has_more": False, "first_id": "claude-opus-5-5", "last_id": "claude-haiku-5-5"},
    "openai": {"object": "list", "data": [{"id": "gpt-5-mini", "object": "model"}, {"id": "gpt-5", "object": "model"}]},
    "gemini": {"models": [{"name": "models/gemini-flash-latest", "supportedGenerationMethods": ["generateContent"]},
                          {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]}]},
}
ANSWERS = {
    "claude": {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
               "content": [{"type": "text", "text": "OK"}], "stop_reason": "end_turn", "stop_sequence": None,
               "usage": {"input_tokens": 12, "output_tokens": 1}},
    "openai": {"id": "c1", "object": "chat.completion", "choices": [{"index": 0, "message": {"role": "assistant",
               "content": "OK"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 12, "completion_tokens": 1}},
    "gemini": {"candidates": [{"content": {"parts": [{"text": "OK"}], "role": "model"}, "finishReason": "STOP"}]},
}


def anthropic_error(kind, message):
    return {"type": "error", "error": {"type": kind, "message": message}}


def openai_error(message, kind="invalid_request_error", code=None):
    return {"error": {"message": message, "type": kind, "param": None, "code": code}}


def google_error(code, status, message, reason=None):
    error = {"code": code, "message": message, "status": status}
    if reason:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason,
                             "domain": "googleapis.com"}]
    return {"error": error}


class FakeService:
    """The provider's answers in order: (status, JSON or text) or an exception to raise. Records every call."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers,
                           "body": json.loads(body) if body else None, "timeout": timeout})
        if not self.answers:
            raise AssertionError(f"An unexpected request: {method} {url}")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        status, value = answer
        return status, value if isinstance(value, str) else json.dumps(value)


def run(provider, *answers, key=None, model=""):
    service = FakeService(*answers)
    check = check_key(provider, key=KEYS[provider] if key is None else key, model=model, transport=service)
    return check, service


class KeyTestErrorsTests(unittest.TestCase):
    def test_a_working_key_lists_the_models_then_sends_one_tiny_request(self):
        for provider in ("claude", "openai", "gemini"):
            with self.subTest(provider):
                check, service = run(provider, (200, MODEL_LISTS[provider]), (200, ANSWERS[provider]))
                self.assertTrue(check.ok, check)
                self.assertEqual(check.kind, "works")
                title = ai_providers.PROVIDERS[provider].title
                self.assertTrue(check.message.startswith(f"{title}: the key ending in ...{KEYS[provider][-4:]} works"),
                                check.message)
                self.assertIn("less than a tenth of a US cent", check.message)
                self.assertEqual(len(service.calls), 2, "The list, then ONE request: nothing more")
                self.assertEqual(service.calls[0]["method"], "GET")
                body = service.calls[1]["body"]
                tokens = (body.get("max_tokens") or body.get("max_completion_tokens")
                          or body.get("generationConfig", {}).get("maxOutputTokens"))
                self.assertLessEqual(tokens, 16, "A minimal request")
                self.assertTrue(check.models)
        self.assertEqual(check.models, ("gemini-flash-latest",), "Only Gemini models that answer requests")

    def test_a_wrong_key_says_so_and_names_where_keys_come_from(self):
        cases = {
            "claude": (401, anthropic_error("authentication_error", "invalid x-api-key")),
            "openai": (401, openai_error("Incorrect API key provided: sk-proj-****QRST. You can find your API key "
                                         "at https://platform.openai.com/account/api-keys.", code="invalid_api_key")),
            "gemini": (400, google_error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.",
                                         "API_KEY_INVALID")),
        }
        for provider, answer in cases.items():
            with self.subTest(provider):
                check, service = run(provider, answer)
                self.assertEqual(check.kind, "wrong_key", check.message)
                self.assertFalse(check.ok)
                self.assertIn("did not accept the key ending in ...", check.message)
                self.assertIn(ai_providers.SUBSCRIPTION_NOTE[provider], check.message)
                self.assertEqual(len(service.calls), 1, "No request after the list refused the key")
        self.assertIn("ChatGPT Plus does not include API use", run("openai", cases["openai"])[0].message)
        self.assertIn("Claude.ai subscription (Pro or Max) does not include API use",
                      run("claude", cases["claude"])[0].message)

    def test_no_credit_is_found_by_the_tiny_request(self):
        cases = {
            "claude": (400, anthropic_error("invalid_request_error", "Your credit balance is too low to access the "
                                                                     "Anthropic API. Please go to Plans & Billing.")),
            "openai": (429, openai_error("You exceeded your current quota, please check your plan and billing "
                                         "details.", kind="insufficient_quota", code="insufficient_quota")),
            "gemini": (429, google_error(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota. Quota exceeded "
                                         "for metric: generate_content_free_tier_requests, limit: 0")),
        }
        for provider, answer in cases.items():
            with self.subTest(provider):
                check, service = run(provider, (200, MODEL_LISTS[provider]), answer)
                self.assertEqual(check.kind, "no_credit", check.message)
                self.assertIn("models listed", check.message, "The key itself works")
                self.assertEqual(len(service.calls), 2, "Asked once: no retry of a quota answer")
        self.assertIn("cannot pay for API use", run("claude", (200, MODEL_LISTS["claude"]), cases["claude"])[0].message)
        billing = run("claude", (200, MODEL_LISTS["claude"]),
                      (402, anthropic_error("billing_error", "There is a problem with your billing.")))[0]
        self.assertEqual(billing.kind, "no_credit")

    def test_a_rate_limit_and_a_busy_service_say_try_again_later(self):
        check, service = run("openai", (200, MODEL_LISTS["openai"]),
                             (429, openai_error("Rate limit reached for gpt-5-mini. You can increase your rate limit "
                                                "by adding a payment method at platform.openai.com/account/billing.",
                                                kind="requests", code="rate_limit_exceeded")))
        self.assertEqual(check.kind, "rate_limit", check.message)
        self.assertTrue(check.retryable)
        self.assertIn("too many requests", check.message)
        self.assertEqual(len(service.calls), 2, "The test is never repeated by itself")
        claude, _service = run("claude", (429, anthropic_error("rate_limit_error", "Number of requests exceeded")))
        self.assertEqual(claude.kind, "rate_limit")
        busy, _service = run("gemini", (200, MODEL_LISTS["gemini"]),
                             (503, google_error(503, "UNAVAILABLE", "The model is overloaded. Try again later.")))
        self.assertEqual(busy.kind, "busy")
        self.assertIn("says nothing about your key", busy.message)
        overloaded, _service = run("claude", (200, MODEL_LISTS["claude"]),
                                   (529, anthropic_error("overloaded_error", "Overloaded")))
        self.assertEqual(overloaded.kind, "busy")

    def test_no_network_is_said_plainly(self):
        for provider, service_name in (("claude", "Anthropic"), ("openai", "OpenAI"), ("gemini", "Google")):
            with self.subTest(provider):
                check, _service = run(provider, OFFLINE)
                self.assertEqual(check.kind, "no_network", check.message)
                self.assertIn(f"could not reach {service_name}", check.message)
                self.assertIn("The key was not checked", check.message)
                self.assertTrue(check.retryable)

    def test_an_account_without_api_access_is_explained(self):
        token = "sk-ant-oat01-FAKEsubscriptiontoken0123456789ABCD"
        check, service = run("claude", key=token)
        self.assertEqual(check.kind, "not_sent")
        self.assertEqual(service.calls, [], "A Claude.ai sign-in token is never sent")
        self.assertIn("Claude.ai sign-in token, not an API key", check.message)
        self.assertIn("does not include API use", check.message)
        no_org, _service = run("openai", (401, openai_error("You must be a member of an organization to use the "
                                                             "API. Please contact us through our help center.",
                                                             code="no_organization")))
        self.assertEqual(no_org.kind, "no_api_access", no_org.message)
        self.assertIn("ChatGPT Plus does not include API use", no_org.message)
        disabled, _service = run("gemini", (403, google_error(
            403, "PERMISSION_DENIED", "Generative Language API has not been used in project 123 before or it is "
                                      "disabled.", "SERVICE_DISABLED")))
        self.assertEqual(disabled.kind, "no_api_access")
        self.assertIn("switched off", disabled.message)
        region, _service = run("openai", (403, openai_error("Country, region, or territory not supported",
                                                            kind="request_forbidden",
                                                            code="unsupported_country_region_territory")))
        self.assertIn("does not offer its API in this country", region.message)
        forbidden, _service = run("claude", (200, MODEL_LISTS["claude"]),
                                  (403, anthropic_error("permission_error", "Your workspace may not use this model.")))
        self.assertEqual(forbidden.kind, "no_api_access")

    def test_an_unknown_model_keeps_the_list_and_says_choose_one(self):
        check, _service = run("openai", (200, MODEL_LISTS["openai"]),
                              (404, openai_error("The model `gpt-9` does not exist or you do not have access to it.",
                                                 code="model_not_found")), model="gpt-9")
        self.assertEqual(check.kind, "unknown_model")
        self.assertIn("'gpt-9'", check.message)
        self.assertEqual(check.models, ("gpt-5", "gpt-5-mini"))

    def test_a_key_with_spaces_or_none_is_not_sent(self):
        for key in ("", "sk-proj two words", "sk-proj-line\nbreak"):
            check, service = run("openai", key=key)
            self.assertEqual(check.kind, "not_sent")
            self.assertEqual(service.calls, [])

    def test_a_server_on_this_pc_is_tested_by_its_model_list(self):
        with mock.patch.object(ai_providers.OllamaProvider, "models", return_value=["qwen3:4b"]):
            check = check_key("ollama")
        self.assertEqual((check.ok, check.message), (True, "Ollama (installed separately): connected, 1 model(s)."))
        refused = urllib.error.URLError(ConnectionRefusedError(10061, "refused"))
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=refused):
            check = check_key("ollama")
        self.assertFalse(check.ok)
        self.assertEqual(check.message, "Ollama (installed separately): Ollama is not running on this PC. Start "
                                        "Ollama, or choose 'Cutroom local model' in Auto Edit > Model Settings (Set Up "
                                        "Local AI installs one when none is installed).")
        self.assertEqual(check_key("local").kind, "not_sent", "Cutroom's own model is never asked from here")


class KeyNeverShownTests(unittest.TestCase):
    """The key in no message, no log line (any logger, any level, with tracebacks) and no exception's text."""

    def scenarios(self, provider):
        key = KEYS[provider]
        listed = (200, MODEL_LISTS[provider])
        echoed = {"error": {"message": f"Bad credentials: Bearer {key} (key {key[5:]})",
                            "type": "invalid_request_error"}}
        return [
            [listed, (200, ANSWERS[provider])],
            [(401, echoed)],
            [listed, (400, echoed)],
            [listed, (429, echoed)],
            [listed, (500, echoed)],
            [listed, (200, f"<html>proxy page for {key}</html>")] if provider != "claude" else [listed, (418, echoed)],
            [OFFLINE],
            [urllib.error.URLError(f"the proxy refused Authorization: Bearer {key}")],
            [OSError(f"connection reset while sending {key}")],
            [ValueError(f"Invalid header value b'Bearer {key}'")],
            [listed, RuntimeError(f"something broke with {key}")],
        ]

    def test_a_fake_key_never_appears_in_any_message_log_line_or_exception_text(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(logging.DEBUG)
        handler.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
        root = logging.getLogger()
        level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        texts = []
        try:
            for provider, key in KEYS.items():
                for answers in self.scenarios(provider):
                    with self.subTest(provider=provider, first=repr(answers[0])[:60]):
                        try:
                            check, _service = run(provider, *answers)
                        except BaseException as error:  # noqa: BLE001 - must not happen at all
                            self.fail(f"check_key raised {type(error).__name__}")
                        self.assertIsInstance(check, KeyCheck)
                        self.assertFalse(check.ok and check.kind != "works")
                        texts += [check.message, repr(check), str(check.models)]
        finally:
            root.removeHandler(handler)
            root.setLevel(level)
        logged = stream.getvalue()
        self.assertIn("Test API Key: claude, works.", logged, "The log says what the test found, by kind only")
        for provider, key in KEYS.items():
            secret = key.split("FAKE", 1)[1]
            for text in texts + [logged]:
                self.assertNotIn(key, text)
                self.assertNotIn(secret, text)
                self.assertNotIn(secret[:12], text)
        self.assertTrue(any("ending in ...WXYZ" in text for text in texts), "Four characters at most are shown")

    def test_the_dialog_shows_the_answer_and_never_the_key(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        import ai_local
        from auto_edit_ui import ModelSettingsDialog
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai_local, "pc_check", return_value={"memory_gb": 8.0, "adapters": []}), \
                mock.patch.object(ai_providers, "check_key", side_effect=AssertionError("asked unpressed")):
            settings = ai_providers.AISettings(folder)
            settings.choose("plan", "openai", "gpt-5-mini")
            dialog = ModelSettingsDialog(settings)  # Opening the dialog asks nothing.
            try:
                self.assertIn("one tiny test request", dialog.test_button.toolTip())
                self.assertIn("less than a tenth of a US cent", dialog.test_button.toolTip())
                self.assertIn("never shown", dialog.test_button.toolTip())
                dialog.key.setText(OPENAI_KEY)
                self.assertEqual(dialog.key.echoMode(), dialog.key.EchoMode.Password)
                check, _service = run("openai", (200, MODEL_LISTS["openai"]),
                                      (429, openai_error("quota", kind="insufficient_quota",
                                                         code="insufficient_quota")))
                dialog.show_test(check)
                self.assertIn("cannot pay for API use", dialog.status.text())
                self.assertNotIn(OPENAI_KEY, dialog.status.text())
                self.assertEqual([dialog.model.itemText(i) for i in range(dialog.model.count())],
                                 ["gpt-5", "gpt-5-mini"])
                self.assertEqual(dialog.model.currentText(), "gpt-5-mini", "The model typed stays")
                self.assertTrue(dialog.test_button.isEnabled())
            finally:
                dialog.deleteLater()

    def test_hide_key_and_the_crash_report_scrubber(self):
        self.assertEqual(hide_key(f"said: {OPENAI_KEY}.", OPENAI_KEY), "said: [key].")
        self.assertNotIn("0123456789abcd", hide_key(f"x {OPENAI_KEY[:-6]}**", OPENAI_KEY))
        self.assertEqual(key_ending(OPENAI_KEY), "the key ending in ...QRST")
        self.assertEqual(key_ending("short-key-123"), "the key", "A short key shows nothing of itself")
        import crash_report
        for key in KEYS.values():
            self.assertNotIn(key, crash_report.scrub(f"Traceback ... {key} ..."))


if __name__ == "__main__":
    unittest.main()
