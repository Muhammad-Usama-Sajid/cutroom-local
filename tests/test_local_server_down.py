"""A model server on this PC that is not running, in plain words (the owner's screenshot of 13 November: a Local
video went to Ollama, which is not installed on his PC - WinError 10061 - and the failure question said "This is
often over in a minute", which is wrong for a server that is not there).

- A refused connection to a server on this PC names the program by its address - Cutroom's own server (8735),
  Ollama (11434), LM Studio (1234), else "the model server at <address>" - and says what to do; still worth trying
  again (Try Again restarts Cutroom's own server).
- busy_service: only a service that answered 429 or 5xx is "busy" (the failure question's "often over in a minute").
- missing_local_server: a Local video whose remembered Ollama / LM Studio does not answer, with no Cutroom model
  installed, is asked about before anything is sent.
No network: the openers are fakes.
"""

import unittest
from unittest import mock
import urllib.error

import ai_providers
from ai_providers import PROVIDERS, ProviderError, busy_service, missing_local_server

REFUSED = urllib.error.URLError(ConnectionRefusedError(10061, "No connection could be made because the target "
                                                              "machine actively refused it"))
GEMINI = {"provider": "gemini", "model": "gemini-flash-latest", "endpoint": ""}
OLLAMA = {"provider": "ollama", "model": "qwen3:4b", "endpoint": PROVIDERS["ollama"].endpoint}
LMSTUDIO = {"provider": "lmstudio", "model": "", "endpoint": PROVIDERS["lmstudio"].endpoint}
OTHER = {"provider": "openai_compatible", "model": "m", "endpoint": "http://127.0.0.1:8080/v1"}


class ServerDownTests(unittest.TestCase):
    def refused(self, url, **options):
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=REFUSED), \
                mock.patch.object(ai_providers, "_sleep", side_effect=AssertionError("a server on this PC is not "
                                                                                     "asked twice")):
            with self.assertRaises(ProviderError) as caught:
                ai_providers._request(url, **options)
        return caught.exception

    def test_ollama_lm_studio_and_another_server_are_named_with_what_to_do(self):
        error = self.refused("http://127.0.0.1:11434/api/chat", body={"model": "qwen3:4b"})
        self.assertEqual(str(error), "Ollama is not running on this PC. Start Ollama, or choose 'Cutroom local model' "
                                     "in Auto Edit > Model Settings (Set Up Local AI installs one when none is "
                                     "installed).")
        self.assertTrue(error.retryable)
        self.assertFalse(busy_service(error), "Not there is not busy")
        self.assertIn("LM Studio is not running on this PC",
                      str(self.refused("http://127.0.0.1:1234/v1/chat/completions", body={})))
        self.assertIn("The model server at http://127.0.0.1:8080 is not running on this PC. Start it, or choose "
                      "'Cutroom local model'", str(self.refused("http://127.0.0.1:8080/v1/models")))
        self.assertIn("Cutroom's local model server stopped", str(self.refused("http://127.0.0.1:8735/v1/models")))

    def test_the_provider_says_it_too(self):
        provider = ai_providers.make("ollama", model="qwen3:4b")
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=REFUSED):
            with self.assertRaisesRegex(ProviderError, "^Ollama is not running on this PC"):
                provider.complete_json("system", "prompt", {"type": "object"})

    def test_cutrooms_own_streaming_server_that_stopped(self):
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=REFUSED):
            with self.assertRaises(ProviderError) as caught:
                ai_providers._stream_chat("http://127.0.0.1:8735/v1/chat/completions", {"model": "m"})
        self.assertEqual(str(caught.exception), "Cutroom's local model server stopped. Try Again starts it again; if "
                                                "it keeps stopping, Auto Edit > Set Up Local AI.")
        self.assertTrue(caught.exception.retryable)

    def test_a_cloud_service_out_of_reach_keeps_its_own_sentence(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError(OSError(11001, "getaddrinfo"))):
            with self.assertRaisesRegex(ProviderError, "Could not reach https://api.openai.com/v1/models"):
                ai_providers._request("https://api.openai.com/v1/models")

    def test_only_a_service_that_answered_429_or_5xx_is_busy(self):
        self.assertTrue(busy_service(ai_providers._busy_error("https://generativelanguage.googleapis.com/x", 503,
                                                              "", 3)))
        self.assertTrue(busy_service(ai_providers._busy_error("https://api.openai.com/v1/x", 429, "", 3)))
        self.assertTrue(busy_service(ai_providers._local_http_error(503, "loading model")))
        self.assertFalse(busy_service(ai_providers._local_http_error(401, "")))
        unauthorized = urllib.error.HTTPError("https://api.openai.com/v1/x", 401, "no", {}, None)
        self.assertFalse(busy_service(ai_providers._http_error(unauthorized, "")))
        self.assertFalse(busy_service(ProviderError("The model did not answer with a JSON object.", retryable=True)))


class MissingLocalServerTests(unittest.TestCase):
    def test_a_local_video_with_nothing_that_could_plan_is_asked_about(self):
        self.assertEqual(missing_local_server(GEMINI, OLLAMA, installed=False, answers=lambda choice: False),
                         "Ollama is not running on this PC and no Cutroom local model is installed. Set up Cutroom's "
                         "local model now?")
        self.assertTrue(missing_local_server(GEMINI, LMSTUDIO, installed=False, answers=lambda c: False)
                        .startswith("LM Studio is not running on this PC"))
        self.assertTrue(missing_local_server(GEMINI, OTHER, installed=False, answers=lambda c: False)
                        .startswith("The model server at http://127.0.0.1:8080/v1 is not running"))

    def test_otherwise_nothing_is_asked(self):
        never = mock.Mock(side_effect=AssertionError("not asked"))
        self.assertEqual(missing_local_server(GEMINI, OLLAMA, installed=True, answers=never), "",
                         "Cutroom's own model plans instead (prefer_installed_local)")
        self.assertEqual(missing_local_server(GEMINI, OLLAMA, installed=False, answers=lambda c: True), "")
        self.assertEqual(missing_local_server(OLLAMA, OLLAMA, installed=False, answers=never), "",
                         "Ollama chosen for plans by the owner: the plan's own error says what is wrong")
        own = {"provider": "local", "model": "", "endpoint": PROVIDERS["local"].endpoint}
        self.assertEqual(missing_local_server(GEMINI, own, installed=False, answers=never), "")
        with mock.patch.object(ai_providers, "server_answers", return_value=False) as probe:
            self.assertTrue(missing_local_server(GEMINI, OLLAMA, installed=False))
        probe.assert_called_once_with(OLLAMA)


if __name__ == "__main__":
    unittest.main()
