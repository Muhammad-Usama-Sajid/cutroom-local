"""Ollama as the owner's main local AI (14 November 2026: Ollama 0.40 with Qwen 3.5 4B on the new laptop).

- The context: Ollama's own default context cuts a long request off without a word, so every request asks for
  OLLAMA_CONTEXT (the same as Cutroom's own 4B model reads), the Modelfile's own setting when larger, and never more
  than the model reads (/api/show model_info "<arch>.context_length").
- Thinking: "think": false for a JSON answer (Qwen3 / 3.5 think by default - slow on a 4B); a model or an Ollama
  that refuses the switch is asked again once without it, and then never with it.
- Progress: the answer is streamed (one JSON object a line); the planner hears the pieces written so far, a limit
  only on silence (OWNER_REQUESTS 84), and Cancel stops at once.
- Pictures: /api/show "vision" is trusted once Cutroom has asked; Qwen 3.5 is a vision model by its name too.
- The suggested model is qwen3.5:4b, and a model Ollama does not have is answered with the `ollama pull` to type.

No real Ollama is reached: urllib's opener for this PC's servers is replaced by a stand-in that answers like Ollama
0.40 does (checked by hand against the owner's Ollama on 14 November)."""

import io
import json
import threading
import time
import unittest
import urllib.error
import urllib.parse
from unittest import mock

import ai_local
import ai_providers
import auto_plan
from ai_providers import PROVIDERS, ProviderError, make

ENDPOINT = "http://127.0.0.1:11434"
SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}, "count": {"type": "integer"},
                                           "ok": {"type": "boolean"}},
          "required": ["title", "count", "ok"]}
ANSWER = {"title": "Bayan", "count": 3, "ok": True}
SHOW_QWEN35 = {"capabilities": ["completion", "vision", "tools", "thinking"],
               "model_info": {"general.architecture": "qwen35", "qwen35.context_length": 262144},
               "parameters": "temperature 1\ntop_k 20"}


class _Response:
    """One answer of the stand-in: a JSON body (read) or a stream of JSON lines (iterated); ``hold`` seconds of
    silence after the lines (ended at once by close, as a closed connection ends a real read)."""

    def __init__(self, lines=(), data=None, hold=0.0):
        self._lines = [json.dumps(line).encode("utf-8") + b"\n" for line in lines]
        self._data = json.dumps(data if data is not None else {}).encode("utf-8")
        self._hold = hold
        self.closed = threading.Event()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self):
        return self._data

    def __iter__(self):
        yield from self._lines
        if self._hold:
            self.closed.wait(self._hold)

    def close(self):
        self.closed.set()


def _http_error(url, code, data):
    return urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(json.dumps(data).encode("utf-8")))


def _pieces(text, size=6, prompt_tokens=4100, written=12):
    lines = [{"model": "m", "message": {"role": "assistant", "content": text[start:start + size]}, "done": False}
             for start in range(0, len(text), size)]
    lines.append({"model": "m", "message": {"role": "assistant", "content": ""}, "done": True,
                  "done_reason": "stop", "prompt_eval_count": prompt_tokens, "eval_count": written})
    return lines


class FakeOllama:
    """Answers /api/show with ``show`` (a dict, or an HTTP error code) and /api/chat with ``chat(body)`` (a
    _Response, or an exception to raise). Every request is kept: (path, body)."""

    def __init__(self, show=None, chat=None):
        self.show = SHOW_QWEN35 if show is None else show
        self.chat = chat or (lambda body: _Response(_pieces(json.dumps(ANSWER))))
        self.requests = []

    def open(self, request, timeout=None):
        path = urllib.parse.urlsplit(request.full_url).path
        body = json.loads(request.data) if request.data else None
        self.requests.append((path, body))
        if path == "/api/show":
            if isinstance(self.show, int):
                raise _http_error(request.full_url, self.show, {"error": f"model '{body['model']}' not found"})
            return _Response(data=self.show)
        if path == "/api/chat":
            answer = self.chat(body)
            if isinstance(answer, BaseException):
                raise answer
            return answer
        raise _http_error(request.full_url, 404, {"error": "404 page not found"})

    def chats(self):
        return [body for path, body in self.requests if path == "/api/chat"]


class OllamaTestCase(unittest.TestCase):
    def setUp(self):
        # What Ollama said of each model is kept for the process: every test starts with nothing known.
        for patcher in (mock.patch.dict(ai_providers._OLLAMA_FACTS, clear=True),
                        mock.patch.object(ai_providers, "_OLLAMA_NO_THINK", set())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def serve(self, fake):
        patcher = mock.patch.object(ai_providers._DIRECT, "open", side_effect=fake.open)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake


class RequestTests(OllamaTestCase):
    def test_a_request_asks_for_the_context_streams_and_turns_thinking_off(self):
        fake = self.serve(FakeOllama())
        provider = make("ollama", model="qwen3.5:4b")
        self.assertEqual(provider.complete_json("sys", "prompt", SCHEMA), ANSWER)
        self.assertEqual(fake.requests[0], ("/api/show", {"model": "qwen3.5:4b"}))
        body = fake.chats()[0]
        self.assertTrue(body["stream"], "Streamed: a limit only on silence")
        self.assertIs(body["think"], False)
        self.assertEqual(body["format"], SCHEMA)
        self.assertEqual(body["options"], {"temperature": 0, "num_ctx": ai_providers.OLLAMA_CONTEXT})
        self.assertEqual(provider.last_usage, {"input": 4100, "output": 12})
        provider.complete_json("sys", "again", SCHEMA)
        self.assertEqual([path for path, _body in fake.requests].count("/api/show"), 1, "Asked once per model")

    def test_the_context_is_cutroom_s_own_and_never_more_than_the_model_reads(self):
        self.assertEqual(ai_providers.OLLAMA_CONTEXT, ai_local.MODELS["qwen3-4b"]["context"])
        self.assertGreaterEqual(ai_providers.OLLAMA_CONTEXT, 8500 + 1000, "The longest request and its answer")
        context = ai_providers.ollama_context
        self.assertEqual(context({}), ai_providers.OLLAMA_CONTEXT, "Ollama not asked: Cutroom's own value")
        self.assertEqual(context({"context": 8192, "num_ctx": 0}), 8192, "A model that reads less")
        self.assertEqual(context({"context": 262144, "num_ctx": 32768}), 32768, "The Modelfile's larger setting")
        self.assertEqual(context({"context": 16384, "num_ctx": 32768}), 16384)
        fake = self.serve(FakeOllama(show={"capabilities": ["completion"],
                                           "model_info": {"llama.context_length": 8192},
                                           "parameters": "num_ctx 4096\nstop \"<|eot|>\""}))
        make("ollama", model="small:1b").complete_json("sys", "prompt", SCHEMA)
        self.assertEqual(fake.chats()[0]["options"]["num_ctx"], 8192)

    def test_a_long_request_asks_for_more_context_and_a_too_long_one_is_refused_before_sending(self):
        """Architecture audit (17 Nov 2026): a request longer than num_ctx was cut by Ollama from its start (the
        commands and the rules) without a word."""
        fake = self.serve(FakeOllama())
        provider = make("ollama", model="qwen3.5:4b")
        long = "word " * 7000  # About 11 700 tokens by count_tokens, with the answer's room over the usual 12 288.
        provider.complete_json("sys", long, SCHEMA)
        asked = fake.chats()[-1]["options"]["num_ctx"]
        self.assertGreater(asked, ai_providers.OLLAMA_CONTEXT)
        self.assertLessEqual(asked, ai_providers.OLLAMA_MAX_CONTEXT)
        self.assertEqual(asked % 1024, 0)
        chats = len(fake.chats())
        with self.assertRaisesRegex(ai_providers.ProviderError, "nothing was sent"):
            provider.complete_json("sys", "word " * 20000, SCHEMA)  # About 33 300 tokens: over 32 768.
        self.assertEqual(len(fake.chats()), chats, "nothing sent")
        provider.complete_json("sys", "short", SCHEMA)
        self.assertEqual(fake.chats()[-1]["options"]["num_ctx"], ai_providers.OLLAMA_CONTEXT, "usual size again")

    def test_an_ollama_that_cannot_say_still_gets_cutroom_s_context(self):
        fake = self.serve(FakeOllama(show=405))
        self.assertEqual(make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA), ANSWER)
        self.assertEqual(fake.chats()[0]["options"]["num_ctx"], ai_providers.OLLAMA_CONTEXT)
        self.assertIs(fake.chats()[0]["think"], False)


class ThinkingTests(OllamaTestCase):
    def test_a_model_that_refuses_the_switch_is_asked_again_without_it_and_remembered(self):
        def chat(body):
            if "think" in body and body["model"] == "llama3.2:3b":
                return _http_error(f"{ENDPOINT}/api/chat", 400, {"error": "\"llama3.2:3b\" does not support thinking"})
            return _Response(_pieces(json.dumps(ANSWER)))
        fake = self.serve(FakeOllama(show=405, chat=chat))
        provider = make("ollama", model="llama3.2:3b")
        self.assertEqual(provider.complete_json("sys", "prompt", SCHEMA), ANSWER)
        self.assertEqual(["think" in body for body in fake.chats()], [True, False], "Once more, without it")
        provider.complete_json("sys", "again", SCHEMA)
        self.assertEqual(["think" in body for body in fake.chats()], [True, False, False], "Remembered")
        other = make("ollama", model="qwen3.5:4b")
        other.complete_json("sys", "prompt", SCHEMA)
        self.assertIs(fake.chats()[-1]["think"], False, "Per model")

    def test_a_model_ollama_says_cannot_think_is_never_sent_the_switch(self):
        fake = self.serve(FakeOllama(show={"capabilities": ["completion", "tools"]}))
        make("ollama", model="llama3.2:3b").complete_json("sys", "prompt", SCHEMA)
        self.assertNotIn("think", fake.chats()[0])

    def test_another_refusal_is_not_retried(self):
        fake = self.serve(FakeOllama(chat=lambda body: _http_error(f"{ENDPOINT}/api/chat", 400,
                                                                   {"error": "invalid format"})))
        with self.assertRaisesRegex(ProviderError, "invalid format"):
            make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA)
        self.assertEqual(len(fake.chats()), 1)


class StreamTests(OllamaTestCase):
    def test_the_answer_is_streamed_with_progress_for_the_planner(self):
        self.serve(FakeOllama(chat=lambda body: _Response(
            [{"message": {"role": "assistant", "content": "", "thinking": "Let me see"}, "done": False}]
            + _pieces(json.dumps(ANSWER), size=4))))
        provider = make("ollama", model="qwen3.5:4b")
        self.assertTrue(provider.reports_progress, "The planner passes progress and Cancel")
        seen = []
        self.assertEqual(provider.complete_json("sys", "prompt", SCHEMA, progress=lambda *r: seen.append(r)), ANSWER)
        self.assertEqual(seen[0], ("reading", 0, 0, 0), "Working, from the start")
        writing = [report[1] for report in seen if report[0] == "writing"]
        self.assertEqual(writing, list(range(1, len(writing) + 1)))
        self.assertGreater(len(writing), 5, "Every piece, the thinking included")
        words = []
        auto_plan.ask(provider, "sys", "prompt", SCHEMA, progress=lambda text, fraction=None: words.append(text))
        self.assertEqual(words[0], "The model is working...")
        self.assertIn("The model is writing the plan: 3 pieces so far.", words)

    def test_cancel_stops_at_once_and_only_silence_is_a_limit(self):
        self.serve(FakeOllama(chat=lambda body: _Response(_pieces('{"title": "x"', size=4)[:2], hold=5.0)))
        cancel = threading.Event()
        threading.Timer(0.4, cancel.set).start()
        started = time.monotonic()
        with self.assertRaises(InterruptedError):
            make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA, cancel_event=cancel)
        self.assertLess(time.monotonic() - started, 1.5, "Cancel does not wait for the next piece")
        with mock.patch.object(ai_providers, "STALL_S", 0.6), \
                self.assertRaisesRegex(ProviderError, "sent nothing for"):
            make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA)

    def test_a_long_answer_is_not_cut_by_a_whole_answer_limit(self):
        """Pieces keep coming for longer than the silence limit in all: the answer is read to its end."""
        class Slow(_Response):
            def __iter__(self):
                for line in self._lines:
                    time.sleep(0.15)
                    yield line
        self.serve(FakeOllama(chat=lambda body: Slow(_pieces(json.dumps(ANSWER), size=8))))
        started = time.monotonic()
        with mock.patch.object(ai_providers, "STALL_S", 0.5):
            self.assertEqual(make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA), ANSWER)
        self.assertGreater(time.monotonic() - started, 0.5)

    def test_reading_a_long_request_in_silence_is_named_for_what_it_is(self):
        self.serve(FakeOllama(chat=lambda body: TimeoutError("timed out")))
        with self.assertRaisesRegex(ProviderError, "did not answer within 10 minutes"):
            make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA)

    def test_an_error_in_the_stream_is_said(self):
        self.serve(FakeOllama(chat=lambda body: _Response([{"error": "model runner has unexpectedly stopped"}])))
        with self.assertRaisesRegex(ProviderError, "Ollama stopped: model runner has unexpectedly stopped"):
            make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA)


class PictureTests(OllamaTestCase):
    def test_qwen_3_5_sees_pictures(self):
        for name in ("qwen3.5:4b", "qwen3.5:0.8b", "qwen3.5:latest", "qwen3.5-4b-instruct"):
            self.assertTrue(ai_providers.model_can_see(name), name)
        self.assertFalse(ai_providers.model_can_see("qwen3:4b"), "Qwen3 reads text only")

    def test_what_ollama_says_of_the_model_is_trusted(self):
        fake = self.serve(FakeOllama(show={"capabilities": ["completion", "vision"]}))
        captioner = make("ollama", model="my-captioner")
        self.assertFalse(captioner.supports_images, "Not asked yet: its name says nothing")
        self.assertEqual(len(fake.requests), 0, "supports_images itself sends nothing")
        captioner.complete_json("sys", "prompt", SCHEMA)
        self.assertTrue(captioner.supports_images, "Ollama said it sees")
        fake.show = {"capabilities": ["completion"]}
        text_only = make("ollama", model="qwen2.5vl-text-only:3b")
        self.assertTrue(text_only.supports_images, "Its name looks like a vision model")
        text_only.complete_json("sys", "prompt", SCHEMA)
        self.assertFalse(text_only.supports_images, "Ollama says it reads text only")

    def test_a_model_ollama_says_is_blind_gets_no_picture(self):
        fake = self.serve(FakeOllama(show={"capabilities": ["completion"]}))
        with mock.patch.object(ai_providers, "prepare_images", return_value=["AAAA"]), \
                self.assertRaisesRegex(ProviderError, "cannot see pictures"):
            make("ollama", model="qwen2.5vl:3b").complete_json("sys", "look", SCHEMA, images=["frame.jpg"])
        self.assertEqual(fake.chats(), [], "No picture was sent")


class ModelTests(OllamaTestCase):
    def test_the_suggested_model_is_qwen_3_5_4b(self):
        self.assertEqual(PROVIDERS["ollama"].model, "qwen3.5:4b")
        self.assertEqual(make("ollama").model, "qwen3.5:4b")

    def test_a_model_not_pulled_says_the_command_to_type(self):
        sentence = ("Ollama does not have the model 'qwen3.5:4b' yet. Open a Command Prompt and type: ollama pull "
                    "qwen3.5:4b - or choose a model you already have in Auto Edit > Model Settings.")
        fake = self.serve(FakeOllama(show=404))
        with self.assertRaises(ProviderError) as caught:
            make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA)
        self.assertEqual(str(caught.exception), sentence)
        self.assertEqual(fake.chats(), [], "Nothing else is sent")
        self.serve(FakeOllama(show=405, chat=lambda body: _http_error(
            f"{ENDPOINT}/api/chat", 404, {"error": "model 'qwen3.5:4b' not found"})))
        with self.assertRaises(ProviderError) as caught:
            make("ollama", model="qwen3.5:4b").complete_json("sys", "prompt", SCHEMA)
        self.assertEqual(str(caught.exception), sentence, "Said the same when only the chat tells")

    def test_test_connection_names_the_pull_for_a_chosen_model_ollama_lacks(self):
        with mock.patch.object(ai_providers.OllamaProvider, "models", return_value=["qwen3:4b"]):
            check = ai_providers.check_key("ollama", model="qwen3.5:4b")
            self.assertTrue(check.ok)
            self.assertIn("connected, 1 model(s). Ollama does not have the model 'qwen3.5:4b' yet", check.message)
            self.assertIn("ollama pull qwen3.5:4b", check.message)
            self.assertNotIn("ollama pull", ai_providers.check_key("ollama", model="qwen3:4b").message)
            self.assertEqual(ai_providers.check_key("ollama").message,
                             "Ollama (installed separately): connected, 1 model(s).", "No model chosen: as before")
        with mock.patch.object(ai_providers.OllamaProvider, "models", return_value=["qwen3.5:latest"]):
            self.assertNotIn("ollama pull", ai_providers.check_key("ollama", model="qwen3.5").message,
                             "Ollama's default tag is :latest")


class GraphicsCardTests(unittest.TestCase):
    """Audit of 14 November 2026: Cutroom's own model on the processor is offered Ollama only when Ollama runs the
    model on the graphics card (/api/ps "size_vram"; the PC's own card when the model is not loaded)."""

    def ps(self, models):
        def opened(url, timeout=None):
            self.asked.append(url)
            if isinstance(models, BaseException):
                raise models
            return _Response(data={"models": models})
        self.asked = []
        return mock.patch.object(ai_providers._DIRECT, "open", side_effect=opened)

    def test_a_loaded_model_says_where_it_runs(self):
        card, cpu = {"graphics_card": False}, {"graphics_card": True}
        loaded = [{"name": "qwen3.5:4b", "model": "qwen3.5:4b", "size": 4_000_000_000, "size_vram": 4_000_000_000}]
        with self.ps(loaded):
            self.assertTrue(ai_providers.ollama_on_card(ENDPOINT, "qwen3.5:4b", check=card))
            self.assertEqual(self.asked, [f"{ENDPOINT}/api/ps"])
        on_cpu = [{"name": "qwen3.5:4b", "size": 4_000_000_000, "size_vram": 0}]
        with self.ps(on_cpu):
            self.assertFalse(ai_providers.ollama_on_card(ENDPOINT, "qwen3.5:4b", check=cpu),
                             "Loaded on the processor: no offer, whatever the PC has")
        with self.ps([{"name": "qwen3.5:latest", "size": 10, "size_vram": 4}]):
            self.assertFalse(ai_providers.ollama_on_card(ENDPOINT, "qwen3.5", check=cpu), "Mostly on the processor")

    def test_a_model_not_loaded_follows_the_pcs_own_card(self):
        with self.ps([]):
            self.assertTrue(ai_providers.ollama_on_card(ENDPOINT, "qwen3.5:4b", check={"graphics_card": True}))
            self.assertFalse(ai_providers.ollama_on_card(ENDPOINT, "qwen3.5:4b", check={"graphics_card": False}))
        with self.ps(urllib.error.URLError("refused")):
            self.assertTrue(ai_providers.ollama_on_card(ENDPOINT, "qwen3.5:4b", check={"graphics_card": True}))
        with self.ps([]), mock.patch.object(ai_providers, "_pc_check", return_value={"graphics_card": True}) as pc:
            self.assertTrue(ai_providers.ollama_on_card(ENDPOINT, "qwen3.5:4b"))
        pc.assert_called_once()


if __name__ == "__main__":
    unittest.main()
