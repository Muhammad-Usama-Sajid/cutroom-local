"""Vision models (order of work step 14, docs/PHASE_B_VISION.md section 2): every provider's request with pictures
(Claude's image blocks, Gemini's inline_data, the OpenAI-compatible data URIs - Cutroom's own streamed server
included - and Ollama's images), the 8-picture limit and the scaling to 1024 pixels, a provider or model that
cannot see refused before anything is sent, the vision task's default by hardware, the frames notice asked once
per provider (a refusal sends nothing), describe_shots' cache, search's ranking, thumbnail_opinion and the vision
choice in Model Settings. No real model or paid service is called: local HTTP servers on port 0, a fake SDK
client, a fake frame store and a scripted provider stand in for them; every data folder is a temporary one."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import base64
import json
import os
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage

import ai_local
import ai_providers
from ai_providers import AISettings, ProviderError, make
import vision_models
from media_engine import RenderCancelled

ANSWER = {"seen": "yes"}


def _picture(path: Path, width: int, height: int, kind: str = "JPG") -> Path:
    """A test picture of one colour, saved as JPEG (or ``kind``)."""
    image = QImage(width, height, QImage.Format.Format_RGB888)
    image.fill(QColor(30, 120, 200))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(str(path), kind, 90)
    return path


def _decoded(data: str) -> QImage:
    image = QImage()
    image.loadFromData(base64.b64decode(data))
    return image


class _Service(BaseHTTPRequestHandler):
    """Ollama's chat, an OpenAI-compatible chat (plain or streamed like llama-server) and Gemini's
    generateContent. A model named "blind" refuses pictures the way the real servers say it."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _send(self, code, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _chunk(self, data) -> None:
        line = b"data: " + (data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")) + b"\n\n"
        self.wfile.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
        self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, body))
        text = json.dumps(ANSWER)
        if self.path == "/api/chat":
            if body.get("model") == "blind-vl":
                self._send(500, {"error": "this model is missing data required for image input"})
            else:
                self._send(200, {"message": {"content": text}, "prompt_eval_count": 700, "eval_count": 9})
        elif self.path == "/v1/chat/completions" and body.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self._chunk({"choices": [{"delta": {}}],
                         "prompt_progress": {"total": 900, "cache": 0, "processed": 900, "time_ms": 3000}})
            for start in range(0, len(text), 5):
                self._chunk({"choices": [{"delta": {"content": text[start:start + 5]}}]})
            self._chunk({"choices": [{"delta": {}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 900, "completion_tokens": 7}})
            self._chunk(b"[DONE]")
            self.wfile.write(b"0\r\n\r\n")
        elif self.path == "/v1/chat/completions":
            if body.get("model") == "blind-vl":
                self._send(400, {"error": {"message": "image input is not supported - you may need to provide "
                                                      "the mmproj"}})
            else:
                self._send(200, {"choices": [{"message": {"content": text}}]})
        elif self.path.endswith(":generateContent"):
            self._send(200, {"candidates": [{"content": {"parts": [{"text": text}]}}]})
        else:
            self._send(404, {})


class ProviderPictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Service)
        cls.server.requests = []
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-vision-"))
        cls.frame = _picture(cls.folder / "frame.jpg", 640, 360)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _sent(self) -> str:
        return base64.b64encode(self.frame.read_bytes()).decode("ascii")

    def test_ollama_puts_the_pictures_on_the_message(self):
        provider = make("ollama", endpoint=self.base, model="qwen2.5vl:3b")
        self.assertTrue(provider.supports_images)
        self.assertEqual(provider.complete_json("sys", "look", {"type": "object"}, images=[self.frame]), ANSWER)
        path, body = self.server.requests[-1]
        self.assertEqual(path, "/api/chat")
        user = body["messages"][1]
        self.assertEqual((user["role"], user["content"]), ("user", "look"))
        self.assertEqual(user["images"], [self._sent()], "A small JPEG is sent as it is")
        provider.complete_json("sys", "plain", {"type": "object"})
        self.assertNotIn("images", self.server.requests[-1][1]["messages"][1], "No pictures: a plain message")

    def test_openai_compatible_servers_send_data_uris(self):
        for provider in (make("lmstudio", endpoint=self.base + "/v1", model="qwen3-vl-4b-instruct"),
                         make("openai", endpoint=self.base + "/v1", model="gpt-5-mini", key="sk-test")):
            self.assertTrue(provider.supports_images, provider.id)
            self.assertEqual(provider.complete_json("sys", "look", {"type": "object"},
                                                    images=[self.frame, self.frame]), ANSWER)
            _path, body = self.server.requests[-1]
            content = body["messages"][1]["content"]
            self.assertEqual([part["type"] for part in content], ["image_url", "image_url", "text"])
            self.assertEqual(content[0]["image_url"]["url"], "data:image/jpeg;base64," + self._sent())
            self.assertEqual(content[-1]["text"], "look")
            self.assertEqual(body["response_format"]["type"], "json_schema")

    def test_cutroom_local_server_streams_an_answer_about_pictures(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            files = {name: folder / name for name in ("llama-server.exe", "model.gguf", "mmproj.gguf")}
            for file in files.values():
                file.write_bytes(b"x")
            record = {"server": str(files["llama-server.exe"]), "model": str(files["model.gguf"]),
                      "mmproj": str(files["mmproj.gguf"]), "model_key": "qwen3-vl-2b", "context": 8192,
                      "build": "cpu"}
            (folder / "local.json").write_text(json.dumps(record), encoding="utf-8")
            with mock.patch.object(ai_local, "_FOLDER", folder):
                provider = make("local", endpoint=self.base + "/v1", model="qwen3-vl-2b")
                self.assertTrue(provider.supports_images, "A Qwen3-VL install sees")
                seen = []
                answer = provider.complete_json("sys", "look", {"type": "object"}, images=[self.frame],
                                                progress=lambda *report: seen.append(report))
                self.assertEqual(answer, ANSWER)
                _path, body = self.server.requests[-1]
                self.assertTrue(body["stream"] and body["return_progress"], "Still the streamed path")
                content = body["messages"][1]["content"]
                self.assertEqual(content[0], {"type": "image_url",
                                              "image_url": {"url": "data:image/jpeg;base64," + self._sent()}})
                self.assertEqual(provider.last_usage, {"input": 900, "output": 7})
                self.assertIn(("reading", 900, 900, 3000, 0), seen)
                files["mmproj.gguf"].unlink()
                self.assertFalse(provider.supports_images, "Without its image encoder the install reads text only")

    def test_the_local_vision_provider_starts_its_server_with_the_first_request(self):
        """vision_provider gives Cutroom's local model wrapped: the server starts on the caller's worker, with the
        first request (here a stand-in for ai_local.SERVER; the owner's server is never reached)."""
        started = []
        fake_server = types.SimpleNamespace(ensure=lambda cancel_event=None: started.append(cancel_event))
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name in ("llama-server.exe", "model.gguf", "mmproj.gguf"):
                (folder / "ai" / name).parent.mkdir(parents=True, exist_ok=True)
                (folder / "ai" / name).write_bytes(b"x")
            (folder / "ai" / "local.json").write_text(json.dumps({
                "server": str(folder / "ai" / "llama-server.exe"), "model": str(folder / "ai" / "model.gguf"),
                "mmproj": str(folder / "ai" / "mmproj.gguf"), "model_key": "qwen3-vl-2b"}), encoding="utf-8")
            settings = AISettings(folder)
            settings.choose("vision", "local", "qwen3-vl-2b", self.base + "/v1")
            with mock.patch.object(ai_local, "_FOLDER", folder / "ai"), \
                    mock.patch.object(ai_local, "SERVER", fake_server):
                provider = vision_models.vision_provider(settings)
                self.assertEqual((provider.id, provider.supports_images, started), ("local", True, []))
                cancel = threading.Event()
                self.assertEqual(provider.complete_json("sys", "look", {}, images=[self.frame], cancel_event=cancel),
                                 ANSWER)
                self.assertEqual(started, [cancel], "Started first, with the request's cancel")
                self.assertTrue(self.server.requests[-1][1]["stream"])

    def test_gemini_sends_inline_data(self):
        provider = make("gemini", model="gemini-flash-latest", key="g-test")
        self.assertTrue(provider.supports_images)
        with mock.patch.object(ai_providers.GeminiProvider, "BASE", self.base):
            self.assertEqual(provider.complete_json("sys", "look", {"type": "object"}, images=[self.frame]), ANSWER)
        path, body = self.server.requests[-1]
        self.assertEqual(path, "/models/gemini-flash-latest:generateContent")
        parts = body["contents"][0]["parts"]
        self.assertEqual(parts[0], {"inline_data": {"mime_type": "image/jpeg", "data": self._sent()}})
        self.assertEqual(parts[-1], {"text": "look"})

    def test_claude_sends_image_blocks(self):
        import anthropic
        calls = []
        block = types.SimpleNamespace(type="text", text=json.dumps(ANSWER))

        class Messages:
            def create(self, **params):
                calls.append(params)
                return types.SimpleNamespace(stop_reason="end_turn", content=[block], stop_details=None)

        fake = types.SimpleNamespace(beta=types.SimpleNamespace(messages=Messages()), messages=Messages())
        provider = make("claude", key="sk-test")
        self.assertTrue(provider.supports_images)
        with mock.patch.object(anthropic, "Anthropic", return_value=fake):
            self.assertEqual(provider.complete_json("sys", "look", {"type": "object"}, images=[self.frame]), ANSWER)
        content = calls[-1]["messages"][0]["content"]
        self.assertEqual(content[0], {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                                   "data": self._sent()}})
        self.assertEqual(content[-1], {"type": "text", "text": "look"})
        with mock.patch.object(anthropic, "Anthropic", return_value=fake):
            provider.complete_json("sys", "words only", {"type": "object"})
        self.assertEqual(calls[-1]["messages"][0]["content"], "words only", "No pictures: the prompt as before")

    def test_a_provider_that_cannot_see_refuses_before_sending(self):
        before = len(self.server.requests)
        text_model = make("ollama", endpoint=self.base, model="qwen3:4b")
        self.assertFalse(text_model.supports_images)
        with self.assertRaisesRegex(ProviderError, "cannot see pictures.*Model Settings"):
            text_model.complete_json("sys", "look", {}, images=[self.frame])
        with self.assertRaisesRegex(ProviderError, "No vision model is chosen"):
            make("none").complete_json("sys", "look", {}, images=[self.frame])
        self.assertFalse(make("none").supports_images)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ai_local, "_FOLDER", Path(folder)):
            local = make("local", endpoint=self.base + "/v1", model="qwen3-4b")
            with self.assertRaisesRegex(ProviderError, "No local model is installed.*Set Up Local AI"):
                local.complete_json("sys", "look", {}, images=[self.frame])
            for name in ("llama-server.exe", "model.gguf"):
                (Path(folder) / name).write_bytes(b"x")
            (Path(folder) / "local.json").write_text(json.dumps({
                "server": str(Path(folder) / "llama-server.exe"), "model": str(Path(folder) / "model.gguf"),
                "model_key": "qwen3-4b"}), encoding="utf-8")
            with self.assertRaisesRegex(ProviderError, r"Qwen3 4B \(4-bit\)\) cannot see pictures"):
                local.complete_json("sys", "look", {}, images=[self.frame])
        self.assertEqual(len(self.server.requests), before, "Nothing was sent")
        # A model that looks like a vision model but is refused by its server: said as what it is.
        for provider in (make("ollama", endpoint=self.base, model="blind-vl"),
                         make("lmstudio", endpoint=self.base + "/v1", model="blind-vl")):
            with self.assertRaisesRegex(ProviderError, "could not look at the pictures"):
                provider.complete_json("sys", "look", {}, images=[self.frame])

    def test_at_most_eight_pictures_each_at_most_1024_pixels(self):
        provider = make("lmstudio", endpoint=self.base + "/v1", model="qwen3-vl-4b")
        before = len(self.server.requests)
        with self.assertRaisesRegex(ProviderError, "at most 8 pictures"):
            provider.complete_json("sys", "look", {}, images=[self.frame] * 9)
        self.assertEqual(len(self.server.requests), before, "Nothing was sent")
        wide = _picture(self.folder / "wide.png", 2000, 1000, "PNG")
        tall = _picture(self.folder / "tall.jpg", 600, 1800)
        provider.complete_json("sys", "look", {}, images=[wide, tall] + [self.frame] * 6)
        content = self.server.requests[-1][1]["messages"][1]["content"]
        self.assertEqual(len(content), 9, "Eight pictures and the words")
        images = [_decoded(part["image_url"]["url"].split(",", 1)[1]) for part in content[:-1]]
        self.assertEqual((images[0].width(), images[0].height()), (1024, 512), "Scaled, its shape kept")
        self.assertEqual((images[1].width(), images[1].height()), (341, 1024))
        self.assertEqual((images[2].width(), images[2].height()), (640, 360), "Small enough: unchanged")
        self.assertTrue(base64.b64decode(content[0]["image_url"]["url"].split(",", 1)[1]).startswith(b"\xff\xd8"),
                        "A PNG is sent as JPEG")
        with self.assertRaisesRegex(ProviderError, "could not be read"):
            ai_providers.prepare_images([self.folder / "missing.jpg"])

    def test_vision_model_names(self):
        for name in ("qwen2.5vl:3b", "qwen3-vl:4b", "llava:7b", "gemma3:4b", "minicpm-v", "llama3.2-vision"):
            self.assertTrue(ai_providers.model_can_see(name), name)
        for name in ("qwen3:4b", "gemma3:1b", "llama3.1:8b", "", "deepseek-r1"):
            self.assertFalse(ai_providers.model_can_see(name), name)


class VisionSettingsTests(unittest.TestCase):
    def check(self, memory_gb, adapters):
        return {"memory_gb": memory_gb, "adapters": adapters, "free_disk_gb": 100.0}

    def test_the_vision_task_defaults_by_hardware(self):
        nvidia, intel = ["NVIDIA GeForce RTX 3060"], ["Intel(R) UHD Graphics 620"]
        cases = [((7.8, intel), "none", ""),            # The owner's laptop: the detectors do the work.
                 ((32.0, intel), "none", ""),           # No graphics card.
                 ((11.9, nvidia), "none", ""),          # Under 12 GB.
                 ((12.0, nvidia), "local", "qwen3-vl-2b"),
                 ((16.0, nvidia), "local", "qwen3-vl-2b"),
                 ((31.9, nvidia), "local", "qwen3-vl-4b")]
        for (memory, adapters), provider, model in cases:
            with tempfile.TemporaryDirectory() as folder, \
                    mock.patch.object(ai_local, "pc_check", return_value=self.check(memory, adapters)) as check, \
                    mock.patch.dict(ai_providers._HARDWARE, clear=True):
                settings = AISettings(folder)
                self.assertIn("vision", AISettings.TASKS)
                choice = settings.choice("vision")
                self.assertEqual((choice["provider"], choice["model"]), (provider, model), (memory, adapters))
                self.assertEqual(set(choice), {"provider", "model", "endpoint"})
                self.assertFalse(settings.chosen("vision"))
                settings.choice("vision")
                AISettings(folder).choice("vision")
                self.assertEqual(check.call_count, 1, "The PC is checked once per run")
                why = settings.vision_default()["why"]
                self.assertIn("detectors" if provider == "none" else "Set Up Local AI", why)
                self.assertEqual(settings.provider("vision").id, provider)

    def test_a_vision_model_that_is_not_installed_gives_way_to_a_seeing_ollama_planner(self):
        """Architecture audit (17 Nov 2026): vision pointed at Qwen3-VL 4B, not installed, while qwen3.5:4b (it sees)
        planned on Ollama - every look was refused."""
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai_local, "pc_check", return_value=self.check(31.9, ["NVIDIA GeForce RTX 2060"])), \
                mock.patch.dict(ai_providers._HARDWARE, clear=True):
            settings = AISettings(folder)
            settings.choose("plan", "ollama", "qwen3.5:4b")
            settings.choose("vision", "local", "qwen3-vl-4b")
            self.assertEqual((settings.choice("vision")["provider"], settings.choice("vision")["model"]),
                             ("ollama", "qwen3.5:4b"), "the installed planner sees")
            with mock.patch.object(ai_local, "installed", return_value={"model_key": "qwen3-vl-4b", "vision": True}):
                self.assertEqual(settings.choice("vision")["provider"], "local", "installed: the owner's choice")
            settings.choose("plan", "ollama", "qwen3:4b")  # Reads text only.
            self.assertEqual(settings.choice("vision")["model"], "qwen3-vl-4b", "a text-only planner: unchanged")

    def test_with_claude_cli_planning_the_seeing_ollama_model_of_the_local_side_takes_the_vision_task(self):
        """The models audit (17 Nov 2026, the new laptop): Cutroom's own local model is removed, Claude (CLI) plans,
        qwen3.5:4b (it sees) was the last model chosen on this PC - vision, Local mode and the PC's default must
        use it, never the removed model."""
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai_local, "pc_check", return_value=self.check(31.9, ["NVIDIA GeForce RTX 2060"])), \
                mock.patch.dict(ai_providers._HARDWARE, clear=True):
            settings = AISettings(folder)
            self.assertEqual(settings.local_choice()["provider"], "local", "nothing chosen yet: as before")
            settings.choose("plan", "ollama", "qwen3.5:4b")
            settings.choose("plan", "claude_cli", "opus")
            pick = lambda choice: (choice["provider"], choice["model"])  # noqa: E731
            self.assertEqual(pick(settings.choice("vision")), ("ollama", "qwen3.5:4b"), "the PC's default")
            self.assertEqual(pick(settings.hardware_vision()), ("ollama", "qwen3.5:4b"))
            self.assertEqual(pick(settings.local_choice()), ("ollama", "qwen3.5:4b"))
            settings.choose("vision", "local", "qwen3-vl-4b")
            self.assertEqual(pick(settings.choice("vision")), ("ollama", "qwen3.5:4b"), "chosen but not installed")
            self.assertEqual(pick(settings.routed_choice("vision", "local")), ("ollama", "qwen3.5:4b"))
            with mock.patch.object(ai_local, "installed", return_value={"model_key": "qwen3-vl-4b", "vision": True}):
                self.assertEqual(settings.choice("vision")["provider"], "local", "installed: the owner's choice")
                self.assertEqual(settings.hardware_vision()["provider"], "local")

    def test_a_paid_planner_sees_and_a_stored_choice_wins(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(ai_local, "pc_check", return_value=self.check(7.8, [])), \
                mock.patch.dict(ai_providers._HARDWARE, clear=True):
            settings = AISettings(folder)
            settings.choose("plan", "claude", "claude-opus-5-5")
            self.assertEqual(settings.choice("vision")["provider"], "claude", "The paid model the owner chose sees")
            settings.choose("vision", "none")
            self.assertEqual(settings.choice("vision")["provider"], "none")
            self.assertTrue(settings.chosen("vision"))
            settings.choose("vision", "ollama", "qwen2.5vl:3b")
            self.assertEqual(settings.choice("vision")["model"], "qwen2.5vl:3b")
            self.assertEqual(settings.choice("plan")["provider"], "claude", "The plan's choice is its own")
            settings.reset("vision")
            self.assertFalse(settings.chosen("vision"))
            self.assertEqual(settings.choice("vision")["provider"], "claude")
            with self.assertRaisesRegex(ProviderError, "only for the vision task"):
                settings.choose("plan", "none")

    def test_frames_are_asked_about_once_and_a_refusal_sends_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = AISettings(folder)
            settings.choose("vision", "gemini", "gemini-flash-latest")
            settings.record_consent("gemini")  # Text for plans was allowed: frames are asked about apart.
            self.assertTrue(settings.consented("gemini"))
            self.assertFalse(settings.consented("gemini", "frames"))
            questions = []

            def no(title, question):
                questions.append((title, question))
                return False
            with mock.patch.object(ai_providers, "_request") as sent:
                with self.assertRaisesRegex(ProviderError, "did not allow sending frames to Gemini.*nothing was sent"):
                    vision_models.vision_provider(settings, no)
                with self.assertRaisesRegex(ProviderError, "did not allow"):
                    vision_models.vision_provider(settings)  # A background job asks nothing.
                sent.assert_not_called()
            self.assertEqual(len(questions), 1)
            self.assertIn(ai_providers.WHAT_LEAVES_FRAMES, questions[0][1])
            self.assertIn("Before Any Frame Leaves", questions[0][0])
            self.assertFalse(settings.consented("gemini", "frames"), "A no records nothing")
            asked = []
            provider = vision_models.vision_provider(settings, lambda *question: asked.append(question) or True)
            self.assertEqual((provider.id, len(asked)), ("gemini", 1))
            self.assertTrue(settings.consented("gemini", "frames"))
            vision_models.vision_provider(settings, lambda *question: asked.append(question) or True)
            vision_models.vision_provider(settings)
            self.assertEqual(len(asked), 1, "Asked once per provider")
            self.assertFalse(settings.consented("claude", "frames"), "Per provider")
            settings.record_consent("gemini", False)
            self.assertTrue(settings.consented("gemini", "frames"), "Text and frames are recorded apart")
            settings.choose("vision", "ollama", "qwen2.5vl:3b")
            self.assertEqual(vision_models.vision_provider(settings, no).id, "ollama", "On this PC: nothing asked")
            settings.choose("vision", "ollama", "qwen3:4b")
            with self.assertRaisesRegex(ProviderError, "cannot see pictures"):
                vision_models.vision_provider(settings, no)
            settings.choose("vision", "none")
            with self.assertRaisesRegex(ProviderError, "No vision model is chosen.*optional"):
                vision_models.vision_provider(settings, no)
            self.assertEqual(len(questions), 1)

    def test_the_consent_dialog_uses_the_same_path(self):
        from PySide6.QtWidgets import QApplication, QMessageBox
        QApplication.instance() or QApplication([])
        import auto_edit_ui
        with tempfile.TemporaryDirectory() as folder:
            settings = AISettings(folder)
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
                self.assertFalse(auto_edit_ui.consent_dialog(None, settings, "openai", "frames"))
            self.assertIn(ai_providers.WHAT_LEAVES_FRAMES, asked.call_args[0][2])
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                self.assertTrue(auto_edit_ui.consent_dialog(None, settings, "openai", "frames"))
            with mock.patch.object(QMessageBox, "question") as asked:
                self.assertTrue(auto_edit_ui.consent_dialog(None, settings, "openai", "frames"))
                self.assertTrue(auto_edit_ui.consent_dialog(None, settings, "ollama", "frames"))
                asked.assert_not_called()
            self.assertFalse(settings.consented("openai"), "The text notice is still its own")


class ModelSettingsVisionTests(unittest.TestCase):
    def test_the_dialog_saves_the_vision_choice(self):
        from PySide6.QtWidgets import QApplication
        QApplication.instance() or QApplication([])
        from auto_edit_ui import ModelSettingsDialog
        check = {"memory_gb": 14.0, "adapters": ["AMD Radeon RX 6600"]}
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ai_local, "pc_check", return_value=check), \
                mock.patch.dict(ai_providers._HARDWARE, clear=True):
            settings = AISettings(folder)
            settings.choose("plan", "ollama", "qwen3:4b")
            dialog = ModelSettingsDialog(settings)
            plan_ids = [dialog.provider.itemData(index) for index in range(dialog.provider.count())]
            self.assertNotIn("none", plan_ids, "A plan needs a model")
            self.assertEqual(dialog.vision.currentData(), "default")
            self.assertIn("Qwen3-VL 2B", dialog.vision.currentText())
            self.assertIn("optional", " ".join(label.text() for label in dialog.findChildren(
                type(dialog.vision_note))).lower())
            dialog.vision.setCurrentIndex(dialog.vision.findData("local:qwen3-vl-4b"))
            self.assertIn("nothing leaves", dialog.vision_note.text())
            dialog._save()
            self.assertEqual(settings.choice("vision"), {"provider": "local", "model": "qwen3-vl-4b",
                                                         "endpoint": "http://127.0.0.1:8735/v1"})
            dialog = ModelSettingsDialog(settings)
            self.assertEqual(dialog.vision.currentData(), "local:qwen3-vl-4b", "The saved choice is shown")
            dialog.vision.setCurrentIndex(dialog.vision.findData("plan"))
            self.assertTrue(dialog.vision_model.isEnabled())
            self.assertIn("not the name of a model that sees", dialog.vision_note.text())
            dialog.vision_model.setText("qwen2.5vl:3b")
            self.assertNotIn("not the name", dialog.vision_note.text())
            dialog._save()
            self.assertEqual(settings.choice("vision")["model"], "qwen2.5vl:3b")
            self.assertEqual(settings.choice("vision")["provider"], "ollama")
            dialog = ModelSettingsDialog(settings)
            self.assertEqual((dialog.vision.currentData(), dialog.vision_model.text()), ("plan", "qwen2.5vl:3b"))
            dialog.vision.setCurrentIndex(dialog.vision.findData("none"))
            dialog._save()
            self.assertEqual(settings.choice("vision")["provider"], "none")
            dialog = ModelSettingsDialog(settings)
            dialog.vision.setCurrentIndex(dialog.vision.findData("default"))
            dialog._save()
            self.assertFalse(settings.chosen("vision"), "Back to the default for this PC")
            settings.choose("vision", "claude", "claude-opus-5-5")
            dialog = ModelSettingsDialog(settings)
            self.assertEqual(dialog.vision.currentData(), "kept")
            self.assertIn(ai_providers.WHAT_LEAVES_FRAMES, dialog.vision_note.text())
            dialog._save()
            self.assertEqual(settings.choice("vision")["provider"], "claude", "Kept as it was")


class FakeStore:
    """vision.VisionStore as far as vision_models uses it: <data>/vision (root), frames() (small stand-in JPEGs),
    and scenes() / save_scenes() keeping scenes/<key>.json as the real store does ({"version", "scenes"})."""

    def __init__(self, data_dir):
        self.root = Path(data_dir) / "vision"
        self.calls, self.saved = [], 0

    def frames(self, path, times_ms, height=360, cancel=None):
        self.calls.append(list(times_ms))
        return [_picture(self.root / "frames" / "fake" / f"{ms}.jpg", 64, 36) for ms in times_ms]

    def _file(self, path) -> Path:
        return self.root / "scenes" / f"{Path(path).name}.json"

    def scenes(self, path):
        try:
            return json.loads(self._file(path).read_text(encoding="utf-8"))["scenes"]
        except OSError:
            return []

    def save_scenes(self, path, scenes):
        self.saved += 1
        self._file(path).parent.mkdir(parents=True, exist_ok=True)
        self._file(path).write_text(json.dumps({"version": 1, "scenes": list(scenes)}), encoding="utf-8")


class ScriptedVision:
    """Describes what it is shown: "frame N at <ms>" from the prompt; ``skip`` leaves frame numbers out."""
    id, model, supports_images = "scripted", "eyes-1", True

    def __init__(self, subjects=None, skip=()):
        self.subjects, self.skip, self.calls = list(subjects or []), set(skip), []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        self.calls.append((system, prompt, schema, list(images or [])))
        if name == "thumbnails":
            return {"frames": [{"frame": number, "score": 1.5 if number == 1 else 0.1 * number, "why": "test"}
                               for number in range(1, len(images) + 1) if number not in self.skip]}
        shots = []
        for number in range(1, len(images) + 1):
            if number in self.skip:
                continue
            subject = self.subjects.pop(0) if self.subjects else ("a person talking", ["person"], ["indoor"])
            shots.append({"frame": number, "description": subject[0], "objects": subject[1], "tags": subject[2]})
        return {"shots": shots}


class DescribeAndSearchTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-scenes-"))
        self.video = self.folder / "talk.mp4"
        self.video.write_bytes(os.urandom(4000))
        self.store = FakeStore(self.folder / "data")

    def test_describe_shots_asks_once_per_shot_and_caches(self):
        model = ScriptedVision([("A dog runs on a sandy beach.", ["Dog", "ball"], ["beach", "outdoor", "wide"]),
                                ("A man speaks to the camera.", ["man", "microphone"], ["close-up", "indoor"]),
                                ("Waves at sunset.", ["sea"], ["sunset"])])
        seen = []
        shots = vision_models.describe_shots(self.store, model, self.video, [4000, 9000], duration_ms=12000,
                                             progress=lambda done, total: seen.append((done, total)))
        self.assertEqual([(shot["start_ms"], shot["end_ms"]) for shot in shots], [(0, 4000), (4000, 9000),
                                                                                  (9000, 12000)])
        self.assertEqual(set(shots[0]), {"start_ms", "end_ms", "description", "objects", "tags"})
        self.assertEqual(shots[0]["objects"], ["dog", "ball"])
        self.assertEqual(self.store.calls, [[2000, 6500, 10500]], "One frame per shot, its middle")
        self.assertEqual(len(model.calls), 1)
        _system, prompt, schema, images = model.calls[0]
        self.assertEqual(len(images), 3)
        self.assertIn("Frame 2: the shot from 0:04.0 to 0:09.0", prompt)
        self.assertEqual(schema, vision_models.DESCRIBE_SCHEMA)
        self.assertEqual(seen, [(3, 3)])
        self.assertEqual(self.store.saved, 1, "Kept through the store")
        kept = self.store.scenes(self.video)
        self.assertEqual([item["frame_ms"] for item in kept], [2000, 6500, 10500])
        self.assertEqual({item["path"] for item in kept}, {str(self.video)})
        again = vision_models.describe_shots(self.store, model, self.video, [4000, 9000], duration_ms=12000)
        self.assertEqual(again, shots)
        self.assertEqual((len(model.calls), self.store.saved), (1, 1), "Kept: not asked again")
        self.assertEqual(vision_models.descriptions(self.store, self.video), shots)
        # Another cut: only the shots that are new are asked about.
        vision_models.describe_shots(self.store, model, self.video, [(0, 4000), (4000, 6000), (6000, 9000)])
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(len(model.calls[1][3]), 2)

    def test_groups_left_out_frames_cancel_and_a_model_that_cannot_see(self):
        model = ScriptedVision(skip={2})
        starts = list(range(1000, 6000, 1000))  # Six shots: two requests (4 + 2).
        shots = vision_models.describe_shots(self.store, model, self.video, starts, duration_ms=6000)
        self.assertEqual([len(call[3]) for call in model.calls], [4, 2])
        self.assertEqual([bool(shot["description"]) for shot in shots], [True, False, True, True, True, False])
        retry = ScriptedVision()
        vision_models.describe_shots(self.store, retry, self.video, starts, duration_ms=6000)
        self.assertEqual(len(retry.calls[0][3]), 2, "Only the shots left out are asked again")
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(RenderCancelled):
            vision_models.describe_shots(self.store, ScriptedVision(), self.video, [500], duration_ms=900,
                                         cancel=cancel)
        blind = make("ollama", endpoint="http://127.0.0.1:9", model="qwen3:4b")
        calls = len(self.store.calls)
        with self.assertRaisesRegex(ProviderError, "cannot see pictures"):
            vision_models.describe_shots(self.store, blind, self.video, [700], duration_ms=900)
        with self.assertRaisesRegex(ProviderError, "No vision model"):
            vision_models.describe_shots(self.store, None, self.video, [700], duration_ms=900)
        self.assertEqual(len(self.store.calls), calls, "No frame was even taken")

    def test_search_ranks_by_word_overlap(self):
        other = self.folder / "walk.mp4"
        other.write_bytes(os.urandom(5000))
        vision_models.describe_shots(self.store, ScriptedVision([
            ("A dog runs on a sandy beach.", ["dog", "ball"], ["beach", "outdoor"]),
            ("A man speaks to the camera.", ["man"], ["close-up"])]), self.video, [3000], duration_ms=5000)
        vision_models.describe_shots(self.store, ScriptedVision([
            ("Two dogs sleep beside a sofa.", ["sofa"], ["indoor"]),
            ("A city street at night.", ["cars", "street"], ["night"])]), other, [(0, 2000), (2000, 8000)])
        results = vision_models.search(self.store, "dog on the beach")
        self.assertEqual([(Path(path).name, start) for path, start, _end, _score in results],
                         [("talk.mp4", 0), ("walk.mp4", 0)])
        self.assertEqual(results[0][3], 1.0, "Both words among the objects and tags")
        self.assertEqual(results[1][3], 0.3, "'dogs' in the sentence only")
        self.assertEqual(results[0][:3], (str(self.video), 0, 3000))
        self.assertEqual([(Path(path).name, start) for path, start, _end, _score in
                          vision_models.search(self.store, ["Car", "streets"])], [("walk.mp4", 2000)])
        self.assertEqual(vision_models.search(self.store, "the shot"), [], "Common words alone find nothing")
        self.assertEqual(vision_models.search(self.store, "elephant"), [])
        self.assertEqual(vision_models.search(FakeStore(self.folder / "empty"), "dog"), [])

    def test_thumbnail_opinion_scores_every_frame(self):
        frames = [_picture(self.folder / f"thumb{index}.jpg", 64, 36) for index in range(10)]
        model = ScriptedVision(skip={3})
        scores = vision_models.thumbnail_opinion(model, frames)
        self.assertEqual([len(call[3]) for call in model.calls], [8, 2], "At most 8 pictures a request")
        self.assertEqual(len(scores), 10)
        self.assertEqual(scores[0], 1.0, "Held to 0..1")
        self.assertIsNone(scores[2], "No score given: no opinion (thumbnail_scores keeps its own measure)")
        self.assertAlmostEqual(scores[1], 0.2)
        self.assertEqual(scores[8], 1.0, "The second group is numbered from 1 again")
        self.assertEqual(vision_models.thumbnail_opinion(model, []), [])
        with self.assertRaisesRegex(ProviderError, "cannot see"):
            vision_models.thumbnail_opinion(make("ollama", model="qwen3:4b"), frames)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(RenderCancelled):
            vision_models.thumbnail_opinion(model, frames, cancel=cancel)

    def test_with_the_real_store(self):
        """vision.VisionStore's own scenes files (its content key and format), its file lengths and its playback
        pause; only its frames are stand-ins (no FFmpeg here)."""
        try:
            import vision
        except ImportError as error:  # vision.py is built beside this module.
            self.skipTest(f"vision.py is not importable: {error}")
        fake = FakeStore(self.folder / "data")

        class Store(vision.VisionStore):
            def frames(self, path, times_ms, height=360, cancel=None):
                return fake.frames(path, times_ms, height, cancel)

            def info(self, path, cancel=None):
                return {"duration_ms": 7000, "width": 64, "height": 36, "fps": 25.0, "still": False, "video": True}

        store = Store(self.folder / "data")
        model = ScriptedVision([("A red bus in the rain.", ["bus"], ["street", "rain"])])
        shots = vision_models.describe_shots(store, model, self.video, [5000])
        self.assertEqual([(shot["start_ms"], shot["end_ms"]) for shot in shots], [(0, 5000), (5000, 7000)],
                         "The last shot ends at the file's end (the store's length)")
        self.assertTrue((store.root / "scenes" / f"{vision.content_key(self.video)}.json").is_file())
        self.assertEqual(store.scenes(self.video)[0]["description"], "A red bus in the rain.")
        self.assertEqual(vision_models.descriptions(store, self.video), shots)
        self.assertEqual(vision_models.search(store, "buses")[0][:3], (str(self.video), 0, 5000))
        store.paused.set()  # The window plays: a worker's loop holds between two requests.
        done = []
        worker = threading.Thread(target=lambda: done.append(
            vision_models.describe_shots(store, ScriptedVision(), self.video, [(100, 200)])), daemon=True)
        worker.start()
        worker.join(0.4)
        self.assertTrue(worker.is_alive() and not done, "Held while the window plays")
        store.paused.clear()
        worker.join(10)
        self.assertEqual(len(done), 1, "Went on when playback stopped")


class LinesVision:
    """Answers a one-line-per-tile request with ``answers`` (lists of lines), one list per request."""
    id, model, supports_images = "scripted", "eyes-1", True

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        self.calls.append((system, prompt, schema, list(images or []), name))
        return {"lines": self.answers.pop(0) if self.answers else []}


class OneLinePerTileTests(unittest.TestCase):
    """Task EYES (15 Nov 2026): describe_shots(lines=True) sends numbered 4 x 4 sheets and reads one short line per
    tile; vision_provider follows the video's Local / Paid / Mixed mode and its budget; keep_loaded asks Ollama to
    keep the model loaded."""

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-tiles-"))
        self.video = self.folder / "talk.mp4"
        self.video.write_bytes(os.urandom(4000))
        self.store = FakeStore(self.folder / "data")

    def test_a_tile_line_is_read_leniently(self):
        self.assertEqual(vision_models.parse_tile_line("3|man speaking at a desk, books behind|1|Serious."),
                         (3, "man speaking at a desk, books behind", 1, "serious"))
        self.assertEqual(vision_models.parse_tile_line(" Tile 12: mosque dome at sunset | none | calm"),
                         (12, "mosque dome at sunset", 0, "calm"))
        self.assertEqual(vision_models.parse_tile_line("4|a very long answer that goes on and on with words"),
                         (4, "a very long answer that goes on and", None, ""))
        for bad in ("", "no number here|x", "5|", None):
            self.assertIsNone(vision_models.parse_tile_line(bad))

    def test_sixteen_shots_go_as_one_sheet_and_the_left_out_tiles_are_asked_once_more(self):
        first = [f"{number}|shot number {number}|1|calm" for number in range(1, 17) if number not in (5, 9)]
        first.append("9 garbled without a separator")
        model = LinesVision([first, ["1|seventeen|0|calm\n2|eighteen|0|calm"],  # one string, two lines
                             ["1|asked again|2|happy", "2|the ninth|0|calm"]])
        starts = list(range(1000, 18_000, 1000))  # 18 shots: a sheet of 16, then 2.
        shots = vision_models.describe_shots(self.store, model, self.video, starts, duration_ms=18_000, lines=True)
        self.assertEqual([len(call[3]) for call in model.calls], [1, 1, 1], "One sheet a request")
        self.assertEqual(model.calls[0][2], vision_models.LINES_SCHEMA)
        self.assertIn("16 tiles", model.calls[0][1])
        self.assertIn("number|what is shown", model.calls[0][0])
        self.assertEqual(shots[0]["description"], "shot number 1")
        self.assertEqual((shots[0]["people"], shots[0]["mood"], shots[0]["tags"]), (1, "calm", ["calm"]))
        self.assertEqual(shots[4]["description"], "asked again", "Tile 5 was left out: asked again")
        self.assertEqual(shots[8]["description"], "the ninth", "A garbled line is asked again")
        self.assertEqual(shots[16]["description"], "seventeen")
        self.assertIn("2 tiles", model.calls[2][1], "Only the two tiles left out, on a sheet of their own")
        self.assertTrue(all(shot["description"] for shot in shots))
        again = LinesVision([])
        vision_models.describe_shots(self.store, again, self.video, starts, duration_ms=18_000, lines=True)
        self.assertEqual(again.calls, [], "Kept: not asked again")

    def test_lines_without_their_tile_number_are_asked_again(self):
        model = LinesVision([["man at a desk|1|serious", "mosque at night|0|calm", "rocket|0|tense"],
                             ["1|man at a desk|1|serious", "2|mosque at night|0|calm", "3|rocket|0|tense"]])
        shots = vision_models.describe_shots(self.store, model, self.video, [1000, 2000], duration_ms=3000,
                                             lines=True, frame_times=[400, 1500, 2600])
        self.assertEqual(len(model.calls), 2, "Lines without numbers are never matched by their order")
        self.assertEqual([shot["description"] for shot in shots], ["man at a desk", "mosque at night", "rocket"])
        self.assertEqual(self.store.calls[0], [400, 1500, 2600], "The frames the caller named")

    def test_the_mode_routes_the_frames_and_a_paid_one_is_held_to_the_budget(self):
        import ai_budget
        with tempfile.TemporaryDirectory() as folder:
            settings = AISettings(folder)
            settings.choose("vision", "claude", "claude-opus-5-5")
            asked = []
            yes = lambda *question: asked.append(question) or True  # noqa: E731
            try:
                local = vision_models.vision_provider(settings, yes, mode="local")
                self.assertFalse(ai_providers.PROVIDERS[local.id].leaves_pc, "Local: no frame leaves the PC")
            except ProviderError:
                pass  # No seeing model on this PC: nothing is sent either.
            self.assertEqual(asked, [], "Local asks no frames notice")
            ledger = ai_budget.VideoLedger(Path(folder) / "budgets")
            guard = ai_budget.Guard(ledger, "video-1")
            paid = vision_models.vision_provider(settings, yes, mode="paid", guard=guard)
            self.assertIsInstance(paid, ai_budget.GuardedProvider)
            self.assertEqual((paid.id, len(asked)), ("claude", 1), "The frames notice, once")
            settings.choose("vision", "ollama", "qwen2.5vl:3b")
            with mock.patch.object(settings, "paid_choice", return_value=None):
                with self.assertRaisesRegex(ProviderError, "no paid AI is connected"):
                    vision_models.vision_provider(settings, yes, mode="paid")

    def test_keep_loaded_only_asks_ollama_on_this_pc(self):
        self.assertFalse(vision_models.keep_loaded(LinesVision([])))
        remote = make("ollama", endpoint="http://192.0.2.1:11434", model="qwen3.5:4b")
        with mock.patch("urllib.request.urlopen") as opened:
            self.assertFalse(vision_models.keep_loaded(remote))
            opened.assert_not_called()
            local = make("ollama", endpoint="http://127.0.0.1:11434", model="qwen3.5:4b")
            with mock.patch.object(ai_providers, "ollama_facts", return_value={"context": 32768}), \
                    mock.patch.object(ai_providers, "ollama_context", return_value=16384):
                self.assertTrue(vision_models.keep_loaded(local))
        request = opened.call_args[0][0]
        self.assertTrue(request.full_url.endswith("/api/generate"))
        self.assertEqual(json.loads(request.data), {"model": "qwen3.5:4b", "keep_alive": "10m", "stream": False,
                                                    "options": {"num_ctx": 16384}},
                         "The same context as the requests, so Ollama does not load the model twice")


if __name__ == "__main__":
    unittest.main()
