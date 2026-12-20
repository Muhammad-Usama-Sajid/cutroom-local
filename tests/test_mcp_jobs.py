"""Job tools for agents (research of 13 November 2026, combined report rank 15; report 04 section 2.3: "today an agent
cannot finish a video"): transcribe, find Shorts, export and the Watch pass run without the window, one at a time in
the background with a time cap, and write only NEW files next to the project; the MCP server offers them as
cutroom_job_start / cutroom_job_status / cutroom_job_cancel (with --jobs) and the command line as "job". Every test
uses temporary folders, never the owner's."""

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
import unittest
import unittest.mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import command_catalog
import cutroom_cli
import headless
import mcp_server
from mcp_server import Server
from project import Editor, Project, Source
from project_store import load_project, save_new_project
from tests.test_mcp_structured import schema_errors

command_catalog.install_commands()
REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "test_media" / "sample_video.mp4"
SENTENCES = ("Patience is the light of the believer.", "Today we speak about patience in hard times.",
             "When a trial comes, the first moment matters most.", "The heart turns back to its Lord in that moment.",
             "This is why the scholars say patience is at the first strike.",
             "A man came to the Prophet and asked about anger.", "He was told three times: do not become angry.",
             "So the strong one is the one who holds himself.", "Think of a family that lost its home in a flood.",
             "They thanked Allah for the lives that were saved.", "That is the patience we are asked for.",
             "It is not silence; it is trust.", "Let us end with a dua for everyone in difficulty.",
             "May Allah give us patience and gratitude.", "And may He accept from all of us.")


def talk_project(folder: Path, name: str = "talk.cutroom") -> Path:
    """A 2-minute talk with a transcript (its media file is not needed: Find Shorts reads the words)."""
    editor = Editor(Project.new("Patience talk"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    talk = editor.add_source(Source("src-talk", str(folder / "talk.mp4"), "talk.mp4", "Video", 120000, True, True,
                                    1920, 1080, 30.0))
    editor.add_clip(talk, "v1", start_ms=0, in_ms=0, duration_ms=120000)
    cues = [[index * 8000, index * 8000 + 7600, text] for index, text in enumerate(SENTENCES)]
    editor.set_source_transcript(talk, cues)
    path = folder / name
    save_new_project(editor.project, path)
    return path


def call(server, name, arguments):
    return server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                          "params": {"name": name, "arguments": arguments}})["result"]


class FakeRunner:
    """A job runner the test steers: it reports progress, then waits for ``release`` (or a cancel)."""

    def __init__(self, result=None, error=None):
        self.release, self.started = threading.Event(), threading.Event()
        self.result, self.error, self.calls = result, error, []

    def __call__(self, kind, args, progress, cancel):
        self.calls.append((kind, args))
        progress(40, "Halfway there")
        self.started.set()
        while not self.release.is_set():
            if cancel.is_set():
                raise headless.JobCancelled("stopped")
            time.sleep(0.01)
        if self.error:
            raise self.error
        return self.result or {"kind": kind, "ok": True, "summary": "Fake job done.", "files": []}


class JobManagerTests(unittest.TestCase):
    def test_one_job_at_a_time_with_progress_status_and_a_result(self):
        runner = FakeRunner()
        manager = headless.JobManager(runner)
        first = manager.start("transcribe", {"project": "a.cutroom"})
        self.assertEqual(first["state"], "running")
        self.assertTrue(runner.started.wait(5))
        status = manager.status(first["job_id"])
        self.assertEqual((status["progress"], status["message"]), (40, "Halfway there"))
        with self.assertRaisesRegex(RuntimeError, "one job at a time"):
            manager.start("export", {"project": "a.cutroom"})
        runner.release.set()
        done = manager.wait(first["job_id"], 5)
        self.assertEqual((done["state"], done["progress"], done["message"]), ("done", 100, "Fake job done."))
        self.assertEqual(done["result"]["kind"], "transcribe")
        second = manager.start("export", {"project": "a.cutroom"})  # Free again.
        self.assertNotEqual(second["job_id"], first["job_id"])
        self.assertEqual(manager.status()["job_id"], second["job_id"], "no id: the latest job")
        manager.close(5)

    def test_cancel_and_the_time_cap_stop_a_job(self):
        runner = FakeRunner()
        manager = headless.JobManager(runner)
        job = manager.start("find_shorts", {"project": "a.cutroom"})
        self.assertTrue(runner.started.wait(5))
        self.assertEqual(manager.cancel(job["job_id"])["state"], "stopping")
        stopped = manager.wait(job["job_id"], 5)
        self.assertEqual(stopped["state"], "cancelled")
        self.assertEqual(stopped["error"], "The job was cancelled.")
        capped = headless.JobManager(FakeRunner(), time_caps={"export": 0.2})
        job = capped.start("export", {"project": "a.cutroom"})
        timed_out = capped.wait(job["job_id"], 5)
        self.assertEqual(timed_out["state"], "cancelled")
        self.assertIn("time cap", timed_out["error"])

    def test_a_failure_is_reported_and_bad_arguments_are_refused(self):
        runner = FakeRunner(error=ValueError("no speech model"))
        runner.release.set()
        manager = headless.JobManager(runner)
        failed = manager.wait(manager.start("transcribe", {"project": "a.cutroom"})["job_id"], 5)
        self.assertEqual(failed["state"], "failed")
        self.assertIn("no speech model", failed["error"])
        for kind, args, words in (("render", {"project": "a"}, "Unknown job kind"),
                                  ("export", {"project": "a", "overwrite": True}, "does not take overwrite"),
                                  ("export", {}, "needs \"project\"")):
            with self.subTest(kind=kind, args=args), self.assertRaisesRegex(ValueError, words):
                manager.start(kind, args)
        with self.assertRaisesRegex(ValueError, "No job"):
            manager.status("job-unknown")


class JobToolTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-mcp-jobs-", ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        self.project = talk_project(self.root)
        self.original = self.project.read_bytes()
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.close()
        self.temporary.cleanup()

    def server(self, **options) -> Server:
        server = Server(data_dir=self.root / "data", policy_dir=self.root / "policy", **options)
        self.servers.append(server)
        return server

    def tools(self, server) -> dict:
        listed = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        return {tool["name"]: tool for tool in listed}

    def test_the_job_tools_are_opt_in_annotated_and_never_read_only(self):
        self.assertFalse(set(mcp_server.JOB_TOOLS) & set(self.tools(self.server())), "off unless --jobs")
        self.assertFalse(set(mcp_server.JOB_TOOLS) & set(self.tools(self.server(jobs=True, read_only=True))))
        tools = self.tools(self.server(jobs=True))
        self.assertEqual(list(tools)[-3:], list(mcp_server.JOB_TOOLS))
        start, status, cancel = (tools[name] for name in mcp_server.JOB_TOOLS)
        self.assertEqual(start["annotations"], {"title": "Start a job", "readOnlyHint": False,
                                                "destructiveHint": False, "idempotentHint": False,
                                                "openWorldHint": False})
        self.assertTrue(status["annotations"]["readOnlyHint"])
        self.assertFalse(cancel["annotations"]["readOnlyHint"])
        self.assertEqual(start["inputSchema"]["properties"]["kind"]["enum"], list(headless.JOB_KINDS))
        self.assertIn("NEW files", start["description"])
        self.assertEqual(start["outputSchema"], mcp_server.KIT_OUTPUT_SCHEMAS["cutroom_job_start"])
        unknown = call(self.server(), "cutroom_job_start", {"kind": "transcribe", "args": {}})
        self.assertTrue(unknown["isError"], "a server without --jobs does not run them")

    def test_start_status_and_cancel_through_the_server(self):
        runner = FakeRunner()
        server = self.server(jobs=True, root=self.root, job_runner=runner)
        started = call(server, "cutroom_job_start", {"kind": "export", "args": {"project": str(self.project)}})
        self.assertFalse(started["isError"], started["content"][0]["text"])
        job = started["structuredContent"]
        self.assertEqual(schema_errors(job, mcp_server.KIT_OUTPUT_SCHEMAS["cutroom_job_start"]), [])
        self.assertEqual(job["untrusted_data"]["fields"], mcp_server.UNTRUSTED_FIELDS["cutroom_job_start"])
        self.assertTrue(runner.started.wait(5))
        self.assertEqual(runner.calls, [("export", {"project": str(self.project.resolve())})])
        busy = call(server, "cutroom_job_start", {"kind": "transcribe", "args": {"project": str(self.project)}})
        self.assertTrue(busy["isError"])
        self.assertIn("one job at a time", busy["content"][0]["text"])
        status = call(server, "cutroom_job_status", {"job_id": job["job_id"]})["structuredContent"]
        self.assertEqual((status["state"], status["progress"]), ("running", 40))
        cancelled = call(server, "cutroom_job_cancel", {"job_id": job["job_id"]})["structuredContent"]
        self.assertEqual(cancelled["state"], "stopping")
        server.job_manager().wait(job["job_id"], 5)
        final = call(server, "cutroom_job_status", {})["structuredContent"]
        self.assertEqual(final["state"], "cancelled")
        self.assertEqual(schema_errors(final, mcp_server.KIT_OUTPUT_SCHEMAS["cutroom_job_status"]), [])

    def test_the_folder_limit_and_the_arguments_are_checked_before_a_job_starts(self):
        runner = FakeRunner()
        server = self.server(jobs=True, root=self.root / "allowed", job_runner=runner)
        outside = call(server, "cutroom_job_start", {"kind": "transcribe", "args": {"project": str(self.project)}})
        self.assertTrue(outside["isError"])
        self.assertIn("outside the allowed folder", outside["content"][0]["text"])
        typo = call(server, "cutroom_job_start", {"kind": "export", "args": {"project": "x", "ovewrite": True}})
        self.assertTrue(typo["isError"])
        self.assertEqual(runner.calls, [])

    def test_a_real_find_shorts_job_runs_in_its_own_process_and_writes_new_files(self):
        """The default runner (a worker process: cutroom_cli.py job-worker) finds the Shorts in the transcript and
        makes the best one as a new sequence in a NEW project; the project itself stays exactly as it was."""
        server = self.server(jobs=True, root=self.root)
        started = call(server, "cutroom_job_start", {"kind": "find_shorts",
                                                     "args": {"project": str(self.project), "make": 1}})
        self.assertFalse(started["isError"], started["content"][0]["text"])
        job_id = started["structuredContent"]["job_id"]
        deadline = time.monotonic() + 180
        status = started["structuredContent"]
        while status["state"] in ("running", "stopping") and time.monotonic() < deadline:
            time.sleep(0.5)
            status = call(server, "cutroom_job_status", {"job_id": job_id})["structuredContent"]
        self.assertEqual(status["state"], "done", status["error"])
        result = status["result"]
        self.assertEqual(result["kind"], "find_shorts")
        self.assertTrue(result["details"]["candidates"], result["summary"])
        self.assertIn("Ranked by heat score", result["summary"])
        self.assertEqual(result["ai_mode"], "not chosen")
        shorts = Path(result["files"][0])
        self.assertEqual(shorts.name, "talk.shorts.cutroom")
        made = load_project(shorts)
        self.assertEqual(len(made.sequence_names), 2, "the main edit and one Short")
        report = json.loads(Path(result["report"]).read_text(encoding="utf-8"))
        self.assertEqual(Path(result["report"]).name, "talk.find-shorts.json")
        self.assertEqual(report["files"], result["files"])
        self.assertEqual(self.project.read_bytes(), self.original)
        again = call(server, "cutroom_job_start", {"kind": "find_shorts",
                                                   "args": {"project": str(self.project), "make": 1}})
        job_id = again["structuredContent"]["job_id"]
        final = server.job_manager().wait(job_id, 180)
        self.assertEqual(final["state"], "done", final["error"])
        self.assertEqual(Path(final["result"]["files"][0]).name, "talk.shorts (2).cutroom",
                         "a second run never replaces the first one's file")

    def test_a_cancel_reaches_the_worker(self):
        """The worker reads <folder>/cancel: a job cancelled before it got going stops and says so."""
        folder = self.root / "job"
        folder.mkdir()
        (folder / "job.json").write_text(json.dumps({"kind": "find_shorts", "args": {"project": str(self.project)},
                                                     "data_dir": str(self.root / "data")}), encoding="utf-8")
        (folder / "cancel").write_text("cancel", encoding="utf-8")
        self.assertEqual(headless.work_in_folder(folder), 0)
        answer = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((answer["ok"], answer["cancelled"]), (False, True))
        self.assertFalse(list(self.root.glob("talk.find-shorts*.json")))

    def test_a_transcribe_job_needs_a_model_and_never_downloads_one(self):
        before = sorted(path.name for path in self.root.iterdir())
        with unittest.mock.patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": ""}):
            with self.assertRaisesRegex(ValueError, "never downloads"):
                headless.run_job("transcribe", {"project": str(self.project), "redo": True},
                                 data_dir=self.root / "data")
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), before)

    def test_the_command_line_runs_a_job_and_prints_its_result(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cutroom_cli.main(["job", "find_shorts", str(self.project), "--set", "max_s=40",
                                     "--data", str(self.root / "data")])
        self.assertEqual(code, 0, out.getvalue())
        result = json.loads(out.getvalue())
        self.assertEqual((result["kind"], result["files"]), ("find_shorts", []), "no make: no new project")
        self.assertTrue(Path(result["report"]).is_file())
        self.assertTrue(all(row["duration_ms"] <= 40000 for row in result["details"]["candidates"]))
        with contextlib.redirect_stdout(io.StringIO()) as bad:
            self.assertEqual(cutroom_cli.main(["job", "export", str(self.project), "--set", "nonsense"]), 2)
        self.assertIn("key=value", bad.getvalue())


@unittest.skipUnless(SAMPLE.is_file(), "test_media/sample_video.mp4 is not on this PC")
class RealExportTests(unittest.TestCase):
    """One real tiny job: a 1.5 s export with Export Media's starting values and the export audit (about 10 s)."""

    def setUp(self):
        from content_policy import ContentPolicy
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-job-export-", ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        media = self.root / "clip.mp4"
        shutil.copyfile(SAMPLE, media)
        from media_engine import probe_media
        editor = Editor(Project.new("Agent export"))
        editor.set_sequence_settings(width=576, height=432, fps=30)
        source = editor.add_source(probe_media(media))
        editor.add_clip(source, "v1", start_ms=0, in_ms=60000, duration_ms=1500)
        self.project = self.root / "agent.cutroom"
        save_new_project(editor.project, self.project)

        class Calm:  # The content check's classifier: never the owner's model.
            def score(self, picture):
                return 0.01
        self.policy = ContentPolicy(self.root / "policy", classifier=Calm())

    def tearDown(self):
        self.temporary.cleanup()

    def test_export_writes_a_new_file_beside_the_project_and_never_overwrites(self):
        from datetime import date
        import media_engine
        with unittest.mock.patch.dict(os.environ, {"CUTROOM_WHISPER_MODEL": ""}):
            result = headless.run_job("export", {"project": str(self.project)}, data_dir=self.root / "data",
                                      content_policy=self.policy)
        written = Path(result["files"][0])
        self.assertEqual(written, self.root / f"Agent export - {date.today().isoformat()}.mp4")
        facts = media_engine.probe_media(written)
        # The owner's decision 56 (14 November): a recording smaller than 1080p is exported at 1080p, keeping its
        # shape - the 576 x 432 sample (4:3) comes out 1440 x 1080 (it came out 576 x 432 before).
        self.assertEqual((facts.width, facts.height), (1440, 1080))
        self.assertAlmostEqual(facts.duration_ms, 1500, delta=150)
        self.assertNotEqual(result["details"]["audit_status"], "not_checked")
        self.assertTrue(Path(result["report"]).is_file())
        made = written.read_bytes()
        second = headless.run_job("export", {"project": str(self.project), "audit": False},
                                  data_dir=self.root / "data", content_policy=self.policy)
        self.assertEqual(Path(second["files"][0]).name, f"Agent export - {date.today().isoformat()} (2).mp4")
        self.assertEqual(written.read_bytes(), made)
        with self.assertRaisesRegex(FileExistsError, "exists already"):
            headless.run_job("export", {"project": str(self.project), "out": str(written)},
                             data_dir=self.root / "data", content_policy=self.policy)
        with self.assertRaisesRegex(FileExistsError, "never over the project"):
            headless.run_job("export", {"project": str(self.project), "out": str(self.project)},
                             data_dir=self.root / "data", content_policy=self.policy)


if __name__ == "__main__":
    unittest.main()
