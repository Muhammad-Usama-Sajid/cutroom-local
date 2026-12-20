"""Auto Edit with Cutroom's local model on a slow PC (the owner's report of 2026-11-07: "Could not reach
http://127.0.0.1:8735/v1/chat/completions (timed out)" twice, with nothing on screen while it worked).

Measured on the owner's laptop (Core i7-8665U, 4 cores / 8 threads, 7.8 GB): Qwen3 4B reads a request at 9-28
tokens a second and writes at about 4; the planning request was 4 000-8 500 tokens, so the fixed ten-minute limit
cut it off while the server was still reading, and its four slots meant no attempt reused the previous one's work.

Here: the local model's answer is streamed with its reading progress (no limit on the whole answer, only on
silence; Cancel closes the connection at once), the planner turns the reports into words with the time left, the
request starts with what does not change between plans (so the server's cache serves it again), and the server is
started with one slot, every logical processor for reading and a progress report per 512 tokens. No real model
runs: a small HTTP server streams like llama-server does."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading
import time
import unittest
from unittest import mock

import ai_local
import ai_providers
import auto_plan
import command_catalog
from ai_providers import ProviderError, make
from command_fixtures import FIXTURES

PLAN = {"summary": "Streamed plan", "steps": []}


class _Streaming(BaseHTTPRequestHandler):
    """llama-server's streamed chat completion: prompt_progress chunks, then the answer in pieces, then [DONE].
    ``server.mode``: "ok", "slow" (a pause after the first report), "silent" (headers, then nothing)."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _chunk(self, data) -> None:
        line = b"data: " + (data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")) + b"\n\n"
        self.wfile.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
        self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        mode = self.server.mode
        try:
            self._chunk({"choices": [{"delta": {"role": "assistant", "content": None}}],
                         "prompt_progress": {"total": 1500, "cache": 0, "processed": 0, "time_ms": 0}})
            if mode == "silent":
                time.sleep(3)
                return
            if mode == "slow":
                time.sleep(2)
            self._chunk({"choices": [{"delta": {}}],
                         "prompt_progress": {"total": 1500, "cache": 0, "processed": 512, "time_ms": 20000}})
            self._chunk({"choices": [{"delta": {}}],
                         "prompt_progress": {"total": 1500, "cache": 0, "processed": 1500, "time_ms": 60000}})
            text = json.dumps(PLAN)
            for start in range(0, len(text), 7):
                self._chunk({"choices": [{"delta": {"content": text[start:start + 7]}}]})
            self._chunk({"choices": [{"delta": {}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 1500, "completion_tokens": 9}})
            self._chunk(b"[DONE]")
            self.wfile.write(b"0\r\n\r\n")
        except (ConnectionError, OSError):
            pass  # The client closed the connection (Cancel).


class StreamingAnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Streaming)
        cls.server.requests, cls.server.mode = [], "ok"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_address[1]}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.server.mode = "ok"

    def local(self):
        return make("local", endpoint=self.endpoint, model="qwen3-4b")

    def test_the_local_model_streams_its_reading_progress_and_answer(self):
        provider = self.local()
        self.assertTrue(provider.reports_progress)
        self.assertFalse(make("lmstudio", endpoint=self.endpoint, model="m").reports_progress,
                         "Only Cutroom's own llama.cpp server is asked for its progress")
        seen = []
        answer = provider.complete_json("sys", "prompt", auto_plan.plan_schema({"marker.add"}),
                                        progress=lambda *report: seen.append(report))
        self.assertEqual(answer, PLAN)
        body = self.server.requests[-1]
        self.assertTrue(body["stream"] and body["return_progress"])
        self.assertEqual(body["temperature"], 0)
        reading = [report for report in seen if report[0] == "reading"]
        self.assertEqual([report[1] for report in reading], [0, 512, 1500])
        self.assertTrue(all(report[2] == 1500 for report in reading))
        self.assertTrue(any(report[0] == "writing" for report in seen))
        self.assertEqual(provider.last_usage, {"input": 1500, "output": 9})

    def test_cancel_stops_at_once_and_silence_is_given_up(self):
        self.server.mode = "slow"
        cancel = threading.Event()
        threading.Timer(0.5, cancel.set).start()
        started = time.monotonic()
        with self.assertRaises(InterruptedError):
            self.local().complete_json("sys", "prompt", {}, cancel_event=cancel)
        self.assertLess(time.monotonic() - started, 1.8, "Cancel did not wait for the server's next report")
        self.server.mode = "silent"
        with mock.patch.object(ai_providers, "STALL_S", 1.0), \
                self.assertRaisesRegex(ProviderError, "sent nothing for"):
            self.local().complete_json("sys", "prompt", {})

    def test_the_planner_turns_the_reports_into_words(self):
        command_catalog.install_commands()
        editor, _refs = FIXTURES["basic"]()
        words = []
        plan = auto_plan.make_plan(self.local(), editor.project, "clean_talk",
                                   progress=lambda text, fraction=None: words.append((text, fraction)))
        self.assertEqual(plan.summary, "Streamed plan")
        reading = [(text, fraction) for text, fraction in words if "reading the request" in text]
        # 512 of 1 500 read in 20 s: the other 988 at that speed take about 39 s.
        self.assertIn(("The model is reading the request: 512 of 1,500 pieces, about 39 s left.", 512 / 1500),
                      reading)
        self.assertTrue(any("writing the plan" in text for text, _fraction in words))
        text, fraction = auto_plan.progress_text("reading", 1500, 1500, 60000)
        self.assertEqual((text, fraction), ("The model is reading the request: 1,500 of 1,500 pieces.", 1.0))

    def test_a_timeout_of_a_model_on_this_pc_is_named_for_what_it_is(self):
        """The old message said "Is the service running?" while the server was running and still reading."""
        with mock.patch.object(ai_providers._DIRECT, "open", side_effect=TimeoutError("timed out")), \
                self.assertRaisesRegex(ProviderError, "did not answer within 10 minutes"):
            make("ollama", endpoint="http://127.0.0.1:11434", model="m").complete_json("s", "p", {})


class ShorterRequestsAndAnswersTests(unittest.TestCase):
    """Measured on the owner's laptop: the first real plan read 3 249 pieces in 289 s and wrote 881 in 322 s; a clip
    id is 32 characters (about 20 pieces) and is read and written again in every step that names it."""

    def setUp(self):
        command_catalog.install_commands()
        self.editor, self.refs = FIXTURES["basic"]()
        self.project = self.editor.project

    def test_short_stand_in_ids_go_out_and_the_real_ids_come_back(self):
        aliases = auto_plan.Aliases(self.project)
        clips = sorted(self.project.clips, key=lambda clip: (clip.start_ms, clip.track_id, clip.id))
        first, marker = clips[0], self.project.markers[0]
        prompt, _ = auto_plan.build_prompt(self.project, "documentary", auto_plan.commands_for("documentary"))
        short = aliases.text(prompt)
        self.assertNotIn(first.id, short)
        self.assertIn("- c1: ", short)
        self.assertIn(f"{aliases.to_alias[marker.id]} at", short)
        self.assertLess(len(short), len(prompt))
        args = {"clip_id": "c1", "clip_ids": ["c1", "c2"], "text": "c1", "marker_id": aliases.to_alias[marker.id],
                "ranges": [{"clip_id": "c2", "start_ms": 0}], "track_id": "v1", "other_id": first.id}
        back = aliases.restore(args)
        self.assertEqual(back["clip_id"], first.id)
        self.assertEqual(back["clip_ids"], [first.id, clips[1].id])
        self.assertEqual(back["text"], "c1", "Only arguments that name ids are translated")
        self.assertEqual(back["marker_id"], marker.id)
        self.assertEqual(back["ranges"][0]["clip_id"], clips[1].id)
        self.assertEqual((back["track_id"], back["other_id"]), ("v1", first.id), "Short and real ids stay")

    def test_a_plan_written_with_stand_ins_runs_on_the_real_clips(self):
        class Scripted:
            id, model, reports_progress = "lmstudio", "m", False
            last_usage = None

            def __init__(self):
                self.requests = []

            def complete_json(self, system, request, schema):
                self.requests.append((request, schema))
                return {"summary": "Mark it", "steps": [
                    {"cmd": "marker.add", "args_json": json.dumps({"position_ms": 1500, "name": "c1"}),
                     "reason": "A chapter", "confidence": 0.9},
                    {"cmd": "clip.enable", "args_json": json.dumps({"clip_ids": ["c1"], "enabled": False}),
                     "reason": "Hide it", "confidence": 0.8}]}
        model = Scripted()
        plan = auto_plan.make_plan(model, self.project, "documentary")
        first = sorted(self.project.clips, key=lambda clip: (clip.start_ms, clip.track_id, clip.id))[0]
        self.assertEqual([step.error for step in plan.steps], ["", ""])
        self.assertEqual(plan.steps[1].args["clip_ids"], [first.id])
        self.assertEqual(plan.steps[0].args["name"], "c1")
        request, schema = model.requests[0]
        self.assertNotIn(first.id, request)
        self.assertNotIn("maxLength", json.dumps(schema), "A paid or other service gets the plain schema")
        local = auto_plan.plan_schema({"marker.add"}, short_text=True)
        self.assertEqual(local["properties"]["steps"]["items"]["properties"]["reason"]["maxLength"], 120)
        self.assertTrue(auto_plan.short_answers(make("local", model="qwen3-4b")))

    def test_a_number_written_as_text_is_read_as_the_number_the_command_needs(self):
        """Measured: Qwen3 4B wrote "direction": "1" for track.move (choices -1 / 1) and the step was refused."""
        answer = {"summary": "s", "steps": [
            {"cmd": "track.move", "args_json": json.dumps({"track_id": "v2", "direction": "1"}), "reason": "r",
             "confidence": 0.5},
            {"cmd": "clip.nudge", "args_json": json.dumps({"clip_id": "c1", "frames": "-3"}), "reason": "r",
             "confidence": 0.5},
            {"cmd": "marker.add", "args_json": json.dumps({"position_ms": 1000, "name": "12"}), "reason": "r",
             "confidence": 0.5}]}
        _summary, steps = auto_plan.steps_from_answer(answer, {"track.move", "clip.nudge", "marker.add"})
        self.assertEqual(steps[0].args["direction"], 1)
        self.assertEqual(steps[1].args["frames"], -3)
        self.assertEqual(steps[2].args["name"], "12", "Text stays text where the command wants text")

    def test_cutroom_s_own_model_gets_one_correction_round(self):
        import agent_runtime
        self.assertEqual(agent_runtime.limits_for("local").fix_rounds, 1)
        self.assertEqual(agent_runtime.limits_for("ollama").fix_rounds, agent_runtime.Limits().fix_rounds)

    def test_the_time_left_counts_only_what_was_read_now(self):
        """A correction round starts with most of its request in the server's cache: 3 239 of 4 297 at once, then
        512 more in 88 s (measured). The time left is the rest at that speed, not at the cache's."""
        text, fraction = auto_plan.progress_text("reading", 3751, 4297, 88000, cached=3239)
        self.assertEqual(text, "The model is reading the request: 3,751 of 4,297 pieces, about 1 min 34 s left.")
        self.assertAlmostEqual(fraction, 3751 / 4297)


class RequestOrderTests(unittest.TestCase):
    def test_what_does_not_change_comes_first(self):
        """Two projects, the same goal: the requests share their start (the commands, the rules), so the local
        server's cache serves it to the second plan and to every correction round."""
        command_catalog.install_commands()
        first, _ = FIXTURES["basic"]()
        second, _ = FIXTURES["basic"]()
        second.add_marker(1234, "Another chapter")
        specs = auto_plan.commands_for("documentary")
        one, _ = auto_plan.build_prompt(first.project, "documentary", specs, extra="Rule: fades at cuts.")
        two, _ = auto_plan.build_prompt(second.project, "documentary", specs, extra="Rule: fades at cuts.")
        self.assertTrue(one.startswith("Commands you may use:"))
        self.assertNotEqual(one, two)
        common = 0
        while common < min(len(one), len(two)) and one[common] == two[common]:
            common += 1
        self.assertGreater(common, len(one) * 0.7, "Most of the request is the shared start")
        self.assertLess(one.index("Rule: fades at cuts."), one.index("Goal: Documentary"))


class InstallFollowsTheDataFolderTests(unittest.TestCase):
    def test_a_window_with_its_own_data_folder_sees_no_install_of_another(self):
        """A test's or the Self-Test's window never reaches the owner's model: the install is the data folder's."""
        import os
        import tempfile
        from pathlib import Path
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        before = ai_local._FOLDER
        try:
            with tempfile.TemporaryDirectory() as folder:
                owner = Path(folder) / "owner"
                (owner / "ai").mkdir(parents=True)
                for name in ("llama-server.exe", "model.gguf"):
                    (owner / "ai" / name).write_bytes(b"stand-in")
                (owner / "ai" / "local.json").write_text(json.dumps(
                    {"server": str(owner / "ai" / "llama-server.exe"), "model": str(owner / "ai" / "model.gguf"),
                     "model_key": "qwen3-4b", "context": 12288}), encoding="utf-8")
                ai_local.configure(owner)
                self.assertEqual(ai_local.installed()["model_key"], "qwen3-4b")
                from main_window import MainWindow
                window = MainWindow(data_dir=Path(folder) / "test-window", offer_recovery=False)
                try:
                    self.assertEqual(ai_local.install_dir(), (Path(folder) / "test-window").resolve() / "ai")
                    self.assertIsNone(ai_local.installed(), "The owner's install is not this window's")
                finally:
                    window.editor.mark_saved()
                    window.close()
                    window.deleteLater()
                    app.processEvents()
        finally:
            ai_local._FOLDER = before


class WorkingLineTests(unittest.TestCase):
    def test_an_auto_edit_step_shows_what_it_does_the_time_and_a_cancel_button(self):
        """The owner saw nothing while a plan ran for ten minutes: the working line shows the words the worker
        reports (the model's reading progress), a bar, the time so far, and Cancel stops the step."""
        import os
        import tempfile
        from pathlib import Path
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from main_window import MainWindow
        with tempfile.TemporaryDirectory() as folder:
            window = MainWindow(data_dir=Path(folder) / "appdata", offer_recovery=False)
            try:
                window.show()
                controller = window.auto_edit
                outcome = []
                reported = threading.Event()

                def work(cancel, _progress):
                    controller.report(*auto_plan.progress_text("reading", 512, 1500, 20000))
                    reported.set()
                    while not cancel.is_set():
                        time.sleep(0.02)
                    raise InterruptedError("Stopped.")
                controller._start(work, outcome.append, outcome.append, "Auto Edit is planning \"Documentary\"...")
                strip = controller.busy_strip()
                self.assertTrue(strip.isVisible())
                self.assertTrue(strip.cancel.isEnabled())
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and "512 of 1,500" not in strip.words.text():
                    app.processEvents()
                    time.sleep(0.02)
                self.assertEqual(strip.words.text(),
                                 "The model is reading the request: 512 of 1,500 pieces, about 39 s left.")
                self.assertEqual((strip.bar.maximum(), strip.bar.value()), (1000, 341))
                self.assertRegex(strip.elapsed.text(), r"^\d+:\d\d$")
                strip.cancel.click()
                self.assertFalse(strip.cancel.isEnabled())
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and controller.job is not None:
                    app.processEvents()
                    time.sleep(0.02)
                app.processEvents()
                self.assertIsNone(controller.job)
                self.assertFalse(strip.isVisible(), "Hidden once the step is over")
                self.assertEqual(outcome, [], "A cancelled step is neither done nor failed")
                self.assertIn("Auto Edit stopped", window.statusBar().currentMessage())
            finally:
                window.editor.mark_saved()
                window.close()
                window.deleteLater()
                app.processEvents()


class ServerCommandTests(unittest.TestCase):
    def test_one_slot_every_processor_for_reading_and_progress_per_batch(self):
        record = {"server": "llama-server.exe", "model": "m.gguf", "context": 12288, "build": "cpu"}
        with mock.patch.object(ai_local.os, "cpu_count", return_value=8):
            command = ai_local.server_command(record, 8735)
        joined = " ".join(command)
        for expected in ("-t 4", "-tb 8", "--parallel 1", "-b 512", "-c 12288", "--reasoning off", "-fa on"):
            self.assertIn(expected, joined)
        self.assertNotIn("--chat-template-kwargs", joined, "The deprecated switch is gone")
        vulkan = ai_local.server_command({**record, "build": "vulkan"}, 8735)
        self.assertEqual(vulkan[-2:], ["-ngl", "99"])

    def test_a_server_of_an_older_cutroom_is_restarted_with_the_current_settings(self):
        server = ai_local.LocalServer(port=18799)
        with mock.patch.object(server, "props", return_value={"total_slots": 4}), \
                mock.patch.object(ai_local, "_listener_pid", return_value=4321), \
                mock.patch.object(ai_local, "_image_name", return_value="llama-server.exe"), \
                mock.patch.object(ai_local.subprocess, "run") as run, \
                mock.patch.object(server, "healthy", return_value=False):
            self.assertTrue(server._replace_stale())
        self.assertEqual(run.call_args.args[0][:3], ["taskkill", "/PID", "4321"])
        with mock.patch.object(server, "props", return_value={"total_slots": 4}), \
                mock.patch.object(ai_local, "_listener_pid", return_value=4321), \
                mock.patch.object(ai_local, "_image_name", return_value="other.exe"), \
                mock.patch.object(ai_local.subprocess, "run") as run:
            self.assertFalse(server._replace_stale(), "Another program's server is never stopped")
        run.assert_not_called()
        with mock.patch.object(server, "props", return_value={"total_slots": 1}), \
                mock.patch.object(ai_local, "_listener_pid") as pid:
            self.assertFalse(server._replace_stale(), "The current settings: used as it is")
        pid.assert_not_called()


if __name__ == "__main__":
    unittest.main()
