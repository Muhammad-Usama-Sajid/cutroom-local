"""A busy cloud model service is asked again before the owner sees an error (the owner's Gemini 503 of 13 November:
"This model is currently experiencing high demand").

ai_providers._request asks a cloud service again after CLOUD_RETRY_WAITS_S when it answers 429 or 5xx, honours a
short Retry-After, never asks a local (loopback) server twice, never retries a refused key, and words the final error
plainly: the service by name, its own sentence (not the raw JSON), and that the key and Cutroom are not at fault.
No network: urllib's urlopen is replaced; no real waiting: ai_providers._sleep is replaced.
"""

import email.message
import io
import json
import unittest
from unittest import mock
import urllib.error

import ai_providers
from ai_providers import ProviderError

GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/gemini-x:generateContent"
LOCAL = "http://127.0.0.1:9/v1/chat/completions"  # Never contacted: the opener is replaced.
BUSY_BODY = json.dumps({"error": {"code": 503, "message": "This model is currently experiencing high demand. Spikes "
                                  "in demand are usually temporary. Please try again later.", "status": "UNAVAILABLE"}})


def http_error(url, code, body=BUSY_BODY, retry_after=None):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(url, code, "error", headers, io.BytesIO(body.encode("utf-8")))


class FakeResponse:
    def __init__(self, value):
        self.data = json.dumps(value).encode("utf-8")

    def read(self):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ProviderRetryTests(unittest.TestCase):
    def setUp(self):
        self.waits = []
        patcher = mock.patch.object(ai_providers, "_sleep", side_effect=self.waits.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_with(self, url, answers, *, local=False):
        calls = []

        def fake_open(request, timeout=None):
            calls.append(request.full_url)
            answer = answers[min(len(calls), len(answers)) - 1]
            if callable(answer):  # A fresh error each time, as a real server sends one.
                raise answer()
            return FakeResponse(answer)

        target = (mock.patch.object(ai_providers._DIRECT, "open", side_effect=fake_open) if local
                  else mock.patch("urllib.request.urlopen", side_effect=fake_open))
        with target:
            try:
                return ai_providers._request(url, body={"x": 1}, headers={"x-goog-api-key": "FAKE-KEY-123456"}), calls
            except ProviderError as error:
                return error, calls

    def test_a_busy_service_is_asked_again_and_the_answer_used(self):
        result, calls = self.run_with(GEMINI, [lambda: http_error(GEMINI, 503), lambda: http_error(GEMINI, 503), {"ok": 1}])
        self.assertEqual(result, {"ok": 1})
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.waits, list(ai_providers.CLOUD_RETRY_WAITS_S))

    def test_still_busy_after_the_retries_gives_one_plain_sentence(self):
        error, calls = self.run_with(GEMINI, [lambda: http_error(GEMINI, 503)])
        self.assertIsInstance(error, ProviderError)
        self.assertEqual(len(calls), len(ai_providers.CLOUD_RETRY_WAITS_S) + 1)
        text = str(error)
        self.assertTrue(text.startswith("Google Gemini is busy right now (503)"), text)
        self.assertIn("experiencing high demand", text)
        self.assertIn("not a problem with your key or with Cutroom", text)
        self.assertIn("tried 3 times", text)
        self.assertNotIn('"status"', text, "The service's sentence, not its raw JSON")
        self.assertNotIn("FAKE-KEY", text, "The key never appears in a message")
        self.assertTrue(error.retryable)
        self.assertEqual(error.status, 503)

    def test_a_rate_limit_names_the_quota_and_honours_a_short_retry_after(self):
        body = json.dumps({"error": {"message": "Quota exceeded for requests per minute."}})
        error, calls = self.run_with(GEMINI, [lambda: http_error(GEMINI, 429, body, retry_after=3)])
        self.assertEqual(self.waits, [3.0, 3.0])
        self.assertIn("too many requests for this key", str(error))
        self.assertIn("Quota exceeded", str(error))

    def test_a_long_retry_after_is_not_waited_for(self):
        error, calls = self.run_with(GEMINI, [lambda: http_error(GEMINI, 429, retry_after=3600)])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.waits, [])
        self.assertIn("Cutroom tried once.", str(error))

    def test_a_refused_key_and_a_bad_request_are_not_asked_again(self):
        error, calls = self.run_with(GEMINI, [lambda: http_error(GEMINI, 401, "{}")])
        self.assertEqual(len(calls), 1)
        self.assertIn("The key was not accepted (401)", str(error))
        error, calls = self.run_with(GEMINI, [lambda: http_error(GEMINI, 400, '{"error": {"message": "bad field"}}')])
        self.assertEqual(len(calls), 1)
        self.assertFalse(error.retryable)
        self.assertEqual(self.waits, [])

    def test_a_local_server_is_never_asked_twice(self):
        error, calls = self.run_with(LOCAL, [lambda: http_error(LOCAL, 503)], local=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.waits, [])
        self.assertTrue(str(error).startswith("The model on this PC is still loading or busy"), str(error))
        self.assertTrue(error.retryable)

    def test_local_errors_are_plain_sentences(self):
        too_long = json.dumps({"error": {"code": 400, "type": "exceed_context_size_error", "message": "the request "
                                         "exceeds the available context size, try increasing it"}})
        error, calls = self.run_with(LOCAL, [lambda: http_error(LOCAL, 400, too_long)], local=True)
        self.assertIn("too long for the model on this PC", str(error))
        self.assertIn("set In and Out", str(error))
        self.assertNotIn('"type"', str(error))
        error = ai_providers._local_http_error(500, '{"error": {"message": "failed to decode the batch"}}')
        self.assertEqual(str(error), "The model on this PC answered 500: failed to decode the batch")
        self.assertIn("key was not accepted (401)", str(ai_providers._local_http_error(401, '{"error": "no"}')))
        self.assertEqual(str(ai_providers._local_http_error(500, '{"error": "out of memory"}')),
                         "The model on this PC answered 500: out of memory")
        loading = ai_providers._local_http_error(503, '{"error": {"message": "Loading model"}}')
        self.assertIn("still loading", str(loading))
        self.assertEqual(self.waits, [], "A local server is never waited for and asked again")


if __name__ == "__main__":
    unittest.main()
