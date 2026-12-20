"""Cutroom's local model (order of work step 9 part 2, ai_local.py): the PC check's recommendation, downloads that
resume and are checked against their published SHA-256, the install record, and the llama-server lifecycle
(started on demand, healthy, stopped). No real model is downloaded here: a local HTTP server serves stand-in files
and a small script stands in for llama-server."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

import ai_local
from ai_local import LocalModelError

PAYLOAD = os.urandom(300_000)


def _stand_in(folder: Path) -> tuple[Path, dict]:
    """A stand-in llama-server and its install record: answers /health like the real one, ignores the model
    arguments, and says what the real one says when its port is taken ("couldn't bind ...")."""
    script = folder / "fake_server.py"
    script.write_text(
        "import sys\nfrom http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_GET(self):\n"
        "        self.send_response(200 if self.path == '/health' else 404); self.end_headers()\n"
        "class S(HTTPServer):\n"
        "    allow_reuse_address = False  # Like a real server: a taken port is a taken port.\n"
        "try:\n"
        "    S(('127.0.0.1', port), H).serve_forever()\n"
        "except OSError as error:\n"
        "    print(\"couldn't bind HTTP server socket, hostname: 127.0.0.1, port:\", port, error); sys.exit(1)\n",
        encoding="utf-8")
    launcher = folder / "llama-server.cmd"
    launcher.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    model = folder / "model.gguf"
    model.write_bytes(b"gguf")
    return launcher, {"server": str(launcher), "model": str(model), "model_key": "qwen3-4b", "context": 4096,
                      "build": "cpu"}


class _Health(BaseHTTPRequestHandler):
    """Answers /health like llama-server (a server left from an earlier run)."""

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()


class _Files(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        data = self.server.files.get(self.path)
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        start = 0
        if self.headers.get("Range"):
            start = int(self.headers["Range"].split("=")[1].split("-")[0])
            self.send_response(206)
        else:
            self.send_response(200)
        body = data[start:]
        if self.server.cut_after is not None and not self.headers.get("Range"):
            body = body[:self.server.cut_after]  # The first try is cut short (a dropped connection).
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        self.server.requests.append((self.path, self.headers.get("Range")))


class LocalModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Files)
        cls.server.files, cls.server.requests, cls.server.cut_after = {"/model.gguf": PAYLOAD}, [], None
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_recommendation_follows_memory(self):
        self.assertEqual(ai_local.recommend(4), "qwen3-1.7b")
        self.assertEqual(ai_local.recommend(7.8), "qwen3-4b")
        self.assertEqual(ai_local.recommend(32), "qwen3-8b")
        check = ai_local.pc_check()
        self.assertIn(check["recommended"], ai_local.MODELS)
        self.assertGreater(check["threads"], 0)
        for model in ai_local.MODELS.values():
            self.assertEqual(len(model["sha256"]), 64)

    def test_downloads_resume_and_are_checked(self):
        digest = hashlib.sha256(PAYLOAD).hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "models" / "model.gguf"
            self.server.cut_after = 100_000
            with self.assertRaises(LocalModelError):  # Cut off, and no retry allowed this time.
                ai_local.download(self.base + "/model.gguf", target, len(PAYLOAD), digest, retries=0)
            self.assertFalse(target.exists())
            self.server.cut_after = None
            seen = []
            ai_local.download(self.base + "/model.gguf", target, len(PAYLOAD), digest,
                              progress=lambda done, total: seen.append(done))
            self.assertEqual(target.read_bytes(), PAYLOAD)
            self.assertEqual(self.server.requests[-1][1], "bytes=100000-", "Continued where it stopped")
            self.assertEqual(seen[-1], len(PAYLOAD))
            requests = len(self.server.requests)
            ai_local.download(self.base + "/model.gguf", target, len(PAYLOAD), digest)
            self.assertEqual(len(self.server.requests), requests, "A checked file is not downloaded again")
            # A cut connection is retried by itself and continues where it stopped.
            self.server.cut_after = 120_000
            again = Path(folder) / "again.gguf"
            ai_local.download(self.base + "/model.gguf", again, len(PAYLOAD), digest, retries=2)
            self.assertEqual(again.read_bytes(), PAYLOAD)
            self.server.cut_after = None
            other = Path(folder) / "other.gguf"
            with self.assertRaisesRegex(LocalModelError, "checksum"):
                ai_local.download(self.base + "/model.gguf", other, len(PAYLOAD), "0" * 64)
            self.assertFalse(other.exists() or other.with_name("other.gguf.part").exists())

    def test_install_record_and_the_server_lifecycle(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertIsNone(ai_local.installed(folder))
            _launcher, record = _stand_in(folder)
            (folder / "local.json").write_text(json.dumps(record), encoding="utf-8")
            self.assertEqual(ai_local.installed(folder)["model_key"], "qwen3-4b")
            server = ai_local.LocalServer(port=18735)
            try:
                endpoint = server.ensure(record, wait_s=30)
                self.assertEqual(endpoint, "http://127.0.0.1:18735/v1")
                self.assertTrue(server.healthy())
                self.assertEqual(server.ensure(record), endpoint, "Running already: not started twice")
            finally:
                server.stop()
            self.assertFalse(server.healthy(timeout=1))

    def test_an_orphaned_server_is_adopted_and_a_port_clash_is_named(self):
        """Reviewer's finding 6: a llama-server left from a run that crashed answers on the port: it is used, not
        fought over (said once in the log); when another program holds the port, the error names the port."""
        orphan = HTTPServer(("127.0.0.1", 18736), _Health)
        threading.Thread(target=orphan.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                _launcher, record = _stand_in(Path(folder))
                server = ai_local.LocalServer(port=18736)
                with self.assertLogs("cutroom", level="INFO") as logs:
                    self.assertEqual(server.ensure(record, wait_s=5), "http://127.0.0.1:18736/v1")
                    self.assertEqual(server.ensure(record, wait_s=5), "http://127.0.0.1:18736/v1")
                self.assertIsNone(server.process, "Nothing was started")
                self.assertEqual(len(logs.output), 1, "Said once")
                self.assertIn("18736", logs.output[0])
        finally:
            orphan.shutdown()
            orphan.server_close()
        other = HTTPServer(("127.0.0.1", 18737), _Files)  # Another program on the port: no /health.
        other.files, other.requests, other.cut_after = {}, [], None
        threading.Thread(target=other.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                _launcher, record = _stand_in(Path(folder))
                server = ai_local.LocalServer(port=18737)
                with self.assertRaisesRegex(LocalModelError, "Port 18737 is used by another program"):
                    server.ensure(record, wait_s=30)
                self.assertIsNotNone(server.process.poll(), "The failed start is over, not left running")
        finally:
            other.shutdown()
            other.server_close()

    def test_health_checks_skip_the_system_proxy(self):
        """Reviewer's finding 4: the server on 127.0.0.1 is reached directly, whatever the proxy settings say."""
        import urllib.request
        health = HTTPServer(("127.0.0.1", 18738), _Health)
        threading.Thread(target=health.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(urllib.request, "getproxies", return_value={"http": "http://127.0.0.1:9"}), \
                    mock.patch.object(urllib.request, "proxy_bypass", return_value=False), \
                    mock.patch.object(urllib.request, "_opener", None):
                self.assertTrue(ai_local.LocalServer(port=18738).healthy())
        finally:
            health.shutdown()
            health.server_close()

    def test_unsafe_archives_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            archive = Path(folder) / "bad.zip"
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("../evil.exe", "x")
            with self.assertRaisesRegex(LocalModelError, "unsafe"):
                ai_local._extract(archive, Path(folder) / "out")


class VisionModelTests(unittest.TestCase):
    """Step 14 (docs/PHASE_B_VISION.md section 2): Qwen3-VL 2B and 4B with their image encoders (mmproj), the
    server started with --mmproj, the install record's vision flag, an entry whose checksum is not verified
    refused, and the server restarted when another model was installed since it started. Nothing is downloaded:
    the downloader is replaced by one that writes small stand-in files."""

    def test_the_vision_models_and_their_image_encoders(self):
        for key in ("qwen3-vl-2b", "qwen3-vl-4b"):
            model = ai_local.MODELS[key]
            self.assertTrue(model["vision"])
            self.assertFalse(model.get("unverified"), "Both checksums were read from the published file lists")
            self.assertTrue(model["repo"].startswith("Qwen/Qwen3-VL-") and model["repo"].endswith("-GGUF"))
            for part in (model, model["mmproj"]):
                self.assertEqual(len(part["sha256"]), 64)
                int(part["sha256"], 16)
                self.assertGreater(part["size"], 100_000_000)
            self.assertTrue(model["mmproj"]["file"].startswith("mmproj-"))
        for memory in (4, 7.8, 12, 16, 32, 64):
            self.assertFalse(ai_local.MODELS[ai_local.recommend(memory)].get("vision"),
                             "The text recommendation never picks a vision model")
        self.assertIsNone(ai_local.recommend_vision(7.8, False))
        self.assertIsNone(ai_local.recommend_vision(11.9, True))
        self.assertIsNone(ai_local.recommend_vision(64, False))
        self.assertEqual(ai_local.recommend_vision(12, True), "qwen3-vl-2b")
        self.assertEqual(ai_local.recommend_vision(16, True), "qwen3-vl-2b")
        self.assertEqual(ai_local.recommend_vision(16.5, True), "qwen3-vl-4b")
        self.assertTrue(ai_local.has_graphics_card(["Intel(R) UHD Graphics 620", "NVIDIA GeForce RTX 3050"]))
        self.assertFalse(ai_local.has_graphics_card(["Intel(R) UHD Graphics 620"]))
        with mock.patch.object(ai_local, "memory_gb", return_value=(14.0, 6.0)), \
                mock.patch.object(ai_local, "graphics_adapters", return_value=["AMD Radeon RX 6600"]):
            check = ai_local.pc_check(Path(tempfile.gettempdir()))
        self.assertEqual((check["graphics_card"], check["vision_recommended"]), (True, "qwen3-vl-2b"))
        self.assertEqual(check["recommended"], "qwen3-8b", "The text model is recommended as before")

    def test_the_server_command_and_the_install_record_say_vision(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            _launcher, record = _stand_in(folder)
            self.assertNotIn("--mmproj", ai_local.server_command(record))
            (folder / "local.json").write_text(json.dumps(record), encoding="utf-8")
            self.assertFalse(ai_local.installed(folder)["vision"])
            encoder = folder / "mmproj.gguf"
            encoder.write_bytes(b"gguf")
            vision = {**record, "model_key": "qwen3-vl-2b", "mmproj": str(encoder)}
            command = ai_local.server_command(vision)
            self.assertEqual(command[command.index("--mmproj") + 1], str(encoder))
            (folder / "local.json").write_text(json.dumps(vision), encoding="utf-8")
            self.assertTrue(ai_local.installed(folder)["vision"])
            encoder.unlink()
            gone = ai_local.installed(folder)
            self.assertFalse(gone["vision"], "Without its image encoder the install reads text only")
            self.assertNotIn("--mmproj", ai_local.server_command(gone))

    def test_install_downloads_the_image_encoder_and_refuses_an_unverified_entry(self):
        fetched = []

        def fake_download(url, target, size, sha256, *, progress=None, cancel_event=None, retries=0):
            target = Path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"stand-in")
            fetched.append((url, target.name, size, sha256))
            return target
        free = mock.Mock(free=1 << 50)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ai_local, "download", fake_download), \
                mock.patch.object(ai_local.shutil, "disk_usage", return_value=free):
            folder = Path(folder)
            server = folder / f"llama-{ai_local.LLAMA_RELEASE}-cpu" / "llama-server.exe"
            server.parent.mkdir(parents=True)
            server.write_bytes(b"exe")
            record = ai_local.install("qwen3-vl-2b", "cpu", folder=folder)
            model = ai_local.MODELS["qwen3-vl-2b"]
            self.assertIn((f"https://huggingface.co/{model['repo']}/resolve/main/{model['mmproj']['file']}",
                           model["mmproj"]["file"], model["mmproj"]["size"], model["mmproj"]["sha256"]), fetched)
            self.assertTrue(record["vision"])
            self.assertEqual(Path(record["mmproj"]).name, model["mmproj"]["file"])
            self.assertTrue(ai_local.installed(folder)["vision"])
            fetched.clear()
            text = ai_local.install("qwen3-4b", "cpu", folder=folder)
            self.assertFalse(text["vision"])
            self.assertNotIn("mmproj", text)
            self.assertFalse(any(name.startswith("mmproj") for _url, name, _size, _sha in fetched))
            fetched.clear()
            unverified = {**model, "title": "Qwen3-VL test", "unverified": True}
            with mock.patch.dict(ai_local.MODELS, {"qwen3-vl-test": unverified}):
                with self.assertRaisesRegex(LocalModelError, "could not verify its published checksum"):
                    ai_local.install("qwen3-vl-test", "cpu", folder=folder)
                blank = {**model, "title": "Qwen3-VL blank", "mmproj": {**model["mmproj"], "sha256": ""}}
                ai_local.MODELS["qwen3-vl-test"] = blank
                with self.assertRaisesRegex(LocalModelError, "Choose another model"):
                    ai_local.install("qwen3-vl-test", "cpu", folder=folder)
            self.assertEqual(fetched, [], "Nothing was downloaded for an unverified entry")

    def test_the_server_restarts_for_a_model_installed_since_it_started(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            _launcher, record = _stand_in(folder)
            encoder = folder / "mmproj.gguf"
            encoder.write_bytes(b"gguf")
            server = ai_local.LocalServer(port=18739)
            with mock.patch.object(ai_local, "_FOLDER", folder):
                try:
                    server.ensure(record, wait_s=30)
                    first = server.process
                    self.assertEqual(server.ensure(record, wait_s=30), server.endpoint)
                    self.assertIs(server.process, first, "The same install: the same server")
                    vision = {**record, "model_key": "qwen3-vl-2b", "mmproj": str(encoder), "vision": True}
                    with self.assertLogs("cutroom", level="INFO"):
                        server.ensure(vision, wait_s=30)
                    self.assertIsNot(server.process, first, "Restarted with the newly installed model")
                    self.assertIsNotNone(first.poll(), "The old server is stopped")
                    self.assertIn("--mmproj", server.command)
                    self.assertTrue(server.healthy())
                finally:
                    server.stop()


# llama-server --list-devices of release b11829 on the owner's laptop (14 November 2026, driver 621.24): the graphics
# inside the processor is listed FIRST, with more (shared) memory than the card.
LIST_DEVICES = ("load_backend: loaded Vulkan backend from ggml-vulkan.dll\nAvailable devices:\n"
                "  Vulkan0: Intel(R) UHD Graphics 630 (16440 MiB, 15544 MiB free)\n"
                "  Vulkan1: NVIDIA GeForce RTX 2060 (6169 MiB, 5400 MiB free)\n")
CARD_PC = {"memory_gb": 31.9, "graphics_card": True, "vram_gb": 6.0, "adapters": ["NVIDIA GeForce RTX 2060"],
           "recommended": "qwen3-8b", "build": "vulkan"}


class GraphicsCardAndCacheTests(unittest.TestCase):
    """Audit of 14 November 2026, items 1 and 2: the 16-bit context cache on a PC with memory to spare (reading at
    depth twice as fast on the processor), the graphics-card build pinned to the dedicated card by name, and the
    offer to switch an install made on the processor."""

    def setUp(self):
        self.addCleanup(ai_local._CARDS.clear)
        ai_local._CARDS.clear()

    def record(self, **extra):
        return {"server": "llama-server.exe", "model": "m.gguf", "model_key": "qwen3-4b", "context": 12288,
                "build": "cpu", **extra}

    def test_the_cache_is_16_bit_on_a_pc_with_16_gb_or_more_and_8_bit_where_memory_is_short(self):
        with mock.patch.object(ai_local, "memory_gb", return_value=(31.9, 20.0)):
            big = " ".join(ai_local.server_command(self.record()))
        with mock.patch.object(ai_local, "memory_gb", return_value=(15.8, 8.0)):
            sixteen = " ".join(ai_local.server_command(self.record()))
        with mock.patch.object(ai_local, "memory_gb", return_value=(7.8, 2.0)):
            small = " ".join(ai_local.server_command(self.record()))
        self.assertIn("-fa on -ctk f16 -ctv f16", big)
        self.assertIn("-ctk f16 -ctv f16", sixteen, "A 16 GB PC reports a little less than 16")
        self.assertIn("-fa on -ctk q8_0 -ctv q8_0", small)

    def test_the_card_gets_16_bit_when_model_and_cache_fit_in_its_memory(self):
        four = self.record(build="vulkan", device="Vulkan1", device_gb=6.0)
        command = ai_local.server_command(four)
        joined = " ".join(command)
        self.assertIn("-ctk f16 -ctv f16", joined)  # 2.3 GB model + 1.7 GB cache + 0.5 in 6 GB.
        self.assertEqual(command[-4:], ["--device", "Vulkan1", "-ngl", "99"], "Pinned to the dedicated card")
        eight = self.record(build="vulkan", model_key="qwen3-8b", context=16384, device="Vulkan1", device_gb=6.0)
        self.assertIn("-ctk q8_0 -ctv q8_0", " ".join(ai_local.server_command(eight)))
        self.assertAlmostEqual(ai_local.cache_gb(four), 1.6875)
        self.assertLess(ai_local.cache_gb(four, "q8_0"), 0.9)
        with mock.patch.object(ai_local, "_card_memory_gb", return_value=4.0):
            self.assertEqual(ai_local.cache_type(self.record(build="vulkan")), "q8_0", "The PC's card when not pinned")
        unpinned = ai_local.server_command(self.record(build="vulkan", device_gb=6.0))
        self.assertNotIn("--device", unpinned, "Not known: llama.cpp's own choice")

    def test_the_dedicated_card_is_found_by_name_not_by_its_place(self):
        done = mock.Mock(stdout=LIST_DEVICES, stderr="")
        with mock.patch.object(ai_local.proc_guard, "run", return_value=done) as run:
            devices = ai_local.vulkan_devices("llama-server.exe")
            self.assertEqual(run.call_args.args[0], ["llama-server.exe", "--list-devices"])
            self.assertEqual([item["id"] for item in devices], ["Vulkan0", "Vulkan1"])
            self.assertEqual(ai_local.pick_card(devices), {"id": "Vulkan1", "name": "NVIDIA GeForce RTX 2060",
                                                           "gb": 6.0})
            pinned = ai_local.with_card(self.record(build="vulkan", server="x/llama-server.exe"))
            self.assertEqual((pinned["device"], pinned["device_gb"]), ("Vulkan1", 6.0))
            ai_local.with_card(self.record(build="vulkan", server="x/llama-server.exe"))
            self.assertEqual(run.call_count, 2, "Read once per run for a server")
            self.assertNotIn("device", ai_local.with_card(self.record()), "The processor build is not pinned")
        self.assertIsNone(ai_local.pick_card([{"id": "Vulkan0", "name": "Intel(R) UHD Graphics 630", "gb": 16.1}]))
        with mock.patch.object(ai_local.proc_guard, "run", side_effect=OSError("gone")):
            self.assertEqual(ai_local.vulkan_devices("missing.exe"), [])

    def test_the_switch_to_the_card_is_offered_for_an_install_made_on_the_processor(self):
        self.assertTrue(ai_local.card_switch(self.record(), CARD_PC))
        self.assertTrue(ai_local.card_switch({k: v for k, v in self.record().items() if k != "build"}, CARD_PC))
        self.assertFalse(ai_local.card_switch(self.record(build="vulkan"), CARD_PC), "On the card already")
        self.assertFalse(ai_local.card_switch(self.record(), {**CARD_PC, "build": "cpu"}), "No card that fits")
        self.assertFalse(ai_local.card_switch(self.record(model_key="qwen3-8b"), {**CARD_PC, "vram_gb": 4.0}),
                         "The installed model would not fit in the card's memory")
        self.assertFalse(ai_local.card_switch(None, CARD_PC))

    def test_the_card_build_is_kept_only_when_llama_cpp_sees_a_dedicated_card(self):
        def fake_download(url, target, size, sha256, *, progress=None, cancel_event=None, retries=0):
            target = Path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"stand-in")
            return target
        free = mock.Mock(free=1 << 50)
        intel = [{"id": "Vulkan0", "name": "Intel(R) UHD Graphics 630", "gb": 16.1}]
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ai_local, "download", fake_download), \
                mock.patch.object(ai_local.shutil, "disk_usage", return_value=free):
            folder = Path(folder)
            server = folder / f"llama-{ai_local.LLAMA_RELEASE}-vulkan" / "llama-server.exe"
            server.parent.mkdir(parents=True)
            server.write_bytes(b"exe")
            with mock.patch.object(ai_local, "vulkan_devices", return_value=intel):
                with self.assertRaisesRegex(LocalModelError, "cannot see a graphics card of its own on this PC "
                                                             r"\(it sees: Intel\(R\) UHD Graphics 630\)"):
                    ai_local.install("qwen3-4b", "vulkan", folder=folder)
            self.assertFalse((folder / "local.json").exists(), "The install on the processor stays as it was")
            card = intel + [{"id": "Vulkan1", "name": "NVIDIA GeForce RTX 2060", "gb": 6.0}]
            with mock.patch.object(ai_local, "vulkan_devices", return_value=card):
                record = ai_local.install("qwen3-4b", "vulkan", folder=folder)
            self.assertEqual(record["build"], "vulkan")
            self.assertEqual(json.loads((folder / "local.json").read_text(encoding="utf-8"))["build"], "vulkan")


if __name__ == "__main__":
    unittest.main()
