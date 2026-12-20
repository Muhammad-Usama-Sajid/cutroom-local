"""The Nafay 3D skills run as they are through Claude Code (skill_runner.py; owner, 21 Nov 2026, decision 84).

- install: the three zips unzipped into <data>/skills_work/.claude/skills/<name>/ (the zip's top folder dropped),
  only again when a zip changed; a zip with a path outside its folder is refused.
- The request: "use the <skill> skill", the defaults ("Just go"), never ask or wait, the final JSON line.
- The command line: stream-json, only the tools the skills need, a permission mode that runs headless, the owner's
  own settings left out, the skills NOT switched off (no --safe-mode / --disable-slash-commands).
- A run with a stand-in Claude Code (a small Python program): the request on its stdin, the job folder as its
  folder, no API key in its environment, progress lines, the finished MP4 and the tokens; Cancel ends the whole
  process tree; the time cap; a failure gives the last lines of the log; Claude Code's own error in words.
- import_results: the content check on each file, a NEW sequence per video at its size, one undo step; a blocked
  file is left out. "What Vidu used" lines. The command line's "skill" sub-command.

No real Claude Code runs and nothing reaches the network."""

import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock
import zipfile

import ai_providers
import skill_runner
from content_policy import Verdict
from project import Editor, Project

FAKE_CLAUDE = textwrap.dedent(r'''
    import json, os, subprocess, sys, time
    from pathlib import Path
    mode = os.environ.get("FAKE_MODE", "ok")
    request = sys.stdin.buffer.read().decode("utf-8")
    here = Path.cwd()
    (here / "seen.json").write_text(json.dumps({
        "request": request, "argv": sys.argv[1:], "cwd": str(here),
        "api_key": "ANTHROPIC_API_KEY" in os.environ, "streamclips": os.environ.get("STREAMCLIPS_HOME", ""),
        "faceless": os.environ.get("FACELESS_HOME", ""),
    }), encoding="utf-8")
    def say(event):
        sys.stdout.write(json.dumps(event) + "\n"); sys.stdout.flush()
    say({"type": "system", "subtype": "init", "model": "claude-opus-5-5",
         "skills": ["faceless-shorts", "ai-video-editor", "stream-clips", "debug"]})
    say({"type": "assistant", "message": {"content": [
        {"type": "tool_use", "name": "Skill", "input": {"skill": "faceless-shorts"}},
        {"type": "tool_use", "name": "Bash", "input": {"command": "bash setup.sh", "description": "Setting up"}}]}})
    if mode in ("late", "late-broken"):  # The video is made, then the cap comes during the last check.
        renders = here / "water-day" / "renders"
        renders.mkdir(parents=True)
        made = renders / "water-day.mp4"
        if mode == "late":
            made.write_bytes(Path(os.environ["FAKE_VIDEO"]).read_bytes())
        else:
            made.write_bytes(b"half a video")
        say({"type": "assistant", "message": {"content": [{"type": "text", "text": "Checking the frames"}]}})
        time.sleep(120)
    if mode == "hang":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        (here / "pids.txt").write_text(f"{os.getpid()} {child.pid}", encoding="utf-8")
        time.sleep(120)
    if mode == "fail":
        for number in range(1, 21):
            say({"type": "assistant", "message": {"content": [{"type": "text", "text": f"step {number} done"}]}})
        answer = "It broke.\n" + json.dumps({"files": [], "error": "Chrome was not found"})
        say({"type": "result", "subtype": "success", "is_error": False, "result": answer, "num_turns": 21,
             "usage": {"input_tokens": 10, "output_tokens": 5}})
        sys.exit(0)
    if mode == "limit":
        say({"type": "result", "subtype": "success", "is_error": True, "num_turns": 1,
             "result": "Claude AI usage limit reached|1764000000"})
        sys.exit(1)
    renders = here / "water-day" / "renders"
    renders.mkdir(parents=True)
    video = renders / "water-day.mp4"
    video.write_bytes(b"not really a video")
    answer = "Done.\n" + json.dumps({"files": [str(video)], "extras": [], "style": "deep-dive",
                                     "summary": "A 30 s Short."})
    say({"type": "result", "subtype": "success", "is_error": False, "result": answer, "num_turns": 40,
         "usage": {"input_tokens": 3, "output_tokens": 7},
         "modelUsage": {"claude-opus-5-5": {"inputTokens": 1000, "outputTokens": 200, "cacheReadInputTokens": 5000,
                                            "cacheCreationInputTokens": 300},
                        "claude-haiku-5-5": {"inputTokens": 50, "outputTokens": 10, "cacheReadInputTokens": 0,
                                             "cacheCreationInputTokens": 0}}})
''')


def _alive(pid: int) -> bool:
    """Whether a Windows process still runs (OpenProcess + GetExitCodeProcess; STILL_ACTIVE is 259)."""
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = ctypes.c_ulong()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == 259
    finally:
        kernel.CloseHandle(handle)


def _zip(path: Path, top: str, files: dict) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in files.items():
            archive.writestr(f"{top}/{name}" if top else name, text)
    return path


def _sources(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    _zip(folder / "ai-video-editor.zip", "ai-video-editor", {"SKILL.md": "---\nname: ai-video-editor\n---\n",
                                                             "scripts/render.py": "print(1)\n"})
    _zip(folder / "faceless-shorts-skill.zip", "faceless-shorts", {"SKILL.md": "---\nname: faceless-shorts\n---\n",
                                                                   "scripts/setup.sh": "echo All set\n"})
    _zip(folder / "stream-clips.zip", "stream-clips", {"SKILL.md": "---\nname: stream-clips\n---\n",
                                                       "scripts/streamclips.py": "print(2)\n"})
    return folder


class Base(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="cutroom-skill-")
        self.root = Path(self._temp.name)
        self.data = self.root / "data"
        self.zips = _sources(self.root / "zips")
        self.fake = self.root / "fake_claude.py"
        self.fake.write_text(FAKE_CLAUDE, encoding="utf-8")
        self.exe = [sys.executable, "-I", str(self.fake)]

    def tearDown(self):
        self._temp.cleanup()

    def run_skill(self, mode="ok", **options):
        options.setdefault("data_dir", self.data)
        options.setdefault("source", self.zips)
        options.setdefault("exe", self.exe)
        with mock.patch.dict(os.environ, {"FAKE_MODE": mode, "ANTHROPIC_API_KEY": "sk-should-not-pass"}), \
                mock.patch.object(skill_runner, "ensure_python") as python:
            result = skill_runner.faceless_short("What happens if you drink only water for a day", **options)
        python.assert_called_once_with(self.data)
        return result


class InstallTests(Base):
    def test_three_skills_in_the_work_folders_project_skills(self):
        report = skill_runner.install(self.data, self.zips)
        self.assertEqual(report, {name: "installed" for name in skill_runner.SKILLS})
        root = self.data / "skills_work" / ".claude" / "skills"
        self.assertTrue((root / "ai-video-editor" / "scripts" / "render.py").is_file())
        self.assertTrue((root / "faceless-shorts" / "SKILL.md").is_file())  # The zip's top folder is dropped.
        self.assertFalse((root / "faceless-shorts" / "faceless-shorts").exists())
        self.assertTrue((root / "stream-clips" / "scripts" / "streamclips.py").is_file())
        self.assertEqual(skill_runner.install(self.data, self.zips)["stream-clips"], "up to date")
        _zip(self.zips / "stream-clips.zip", "stream-clips", {"SKILL.md": "---\nname: stream-clips\n---\nnew\n"})
        self.assertEqual(skill_runner.install(self.data, self.zips)["stream-clips"], "installed")
        self.assertIn("new", (root / "stream-clips" / "SKILL.md").read_text(encoding="utf-8"))

    def test_the_source_folder_setting_and_a_missing_zip(self):
        other = self.root / "other"
        other.mkdir()
        skill_runner.save_source(self.data, other)
        self.assertEqual(skill_runner.source_dir(self.data), other)
        self.assertTrue(skill_runner.install(self.data)["faceless-shorts"].startswith("missing"))
        skill_runner.save_source(self.data, self.zips)
        self.assertEqual(skill_runner.install(self.data)["faceless-shorts"], "installed")

    def test_a_zip_with_a_path_outside_its_folder_is_refused(self):
        _zip(self.zips / "stream-clips.zip", "", {"stream-clips/SKILL.md": "x", "../evil.txt": "x"})
        with self.assertRaises(ValueError):
            skill_runner.install(self.data, self.zips, names=["stream-clips"])
        self.assertFalse((self.data / "skills_work" / ".claude" / "evil.txt").exists())
        self.assertFalse((self.data / "skills_work" / ".claude" / "skills" / "evil.txt").exists())


class RequestTests(unittest.TestCase):
    def test_the_request_says_use_the_skill_defaults_no_questions_and_the_final_line(self):
        job = Path("C:/work/jobs/1")
        text = skill_runner.request_text("faceless-shorts",
                                         skill_runner.faceless_short_task("drinking only water", "", "", 30, job), job)
        self.assertIn("Use the faceless-shorts skill", text)
        self.assertIn("Just go", text)
        self.assertIn("defaults", text)
        self.assertIn("Never ask the user anything and never wait", text)
        self.assertIn('{"files": [', text)
        self.assertIn("last line", text)
        self.assertIn(f"--dir \"{job}\"", text)  # The project goes into the job folder.
        self.assertIn("No YouTube upload", text)
        # 21 Nov 2026: a run ended every ffmpeg on the PC with taskkill /IM.
        self.assertIn("Never end processes by name", text)
        self.assertIn("by its PID", text)
        edit = skill_runner.video_edit_task(Path("C:/work/talk.mp4"), "tight pace")
        self.assertIn("tight pace", edit)
        self.assertIn("do not show the list first", edit)
        clips = skill_runner.stream_clips_task("chess", ["https://example.com/v"], 1, "")
        self.assertIn("--clips 1", clips)
        self.assertIn("https://example.com/v", clips)

    def test_the_command_line(self):
        line = skill_runner.command("C:/claude.exe", "opus", Path("C:/data/skills_work"))
        self.assertEqual(line[:2], ["C:/claude.exe", "-p"])
        joined = " ".join(line)
        self.assertIn("--output-format stream-json --verbose", joined)
        self.assertEqual(line[line.index("--tools") + 1], "Bash,Read,Write,Edit,Glob,Grep,Skill")
        self.assertEqual(line[line.index("--allowedTools") + 1], "Bash Read Write Edit Glob Grep Skill")
        self.assertEqual(line[line.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(line[line.index("--permission-prompts") + 1], "none")
        self.assertEqual(line[line.index("--setting-sources") + 1], "project")
        self.assertIn("--strict-mcp-config", line)
        self.assertIn("--no-session-persistence", line)
        self.assertNotIn("--safe-mode", line)  # Safe mode and no slash commands would hide the skills.
        self.assertNotIn("--disable-slash-commands", line)
        self.assertNotIn("bypassPermissions", line)

    def test_the_environment_keeps_the_setup_in_skills_work(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / "skills_work" / "python" / ("Scripts" if os.name == "nt" else "bin")).mkdir(parents=True)
            env = skill_runner.child_env(data, {"PATH": "C:/Windows", "ANTHROPIC_API_KEY": "sk-x", "CLAUDECODE": "1",
                                                "TEMP": "C:/Temp"})
            work = data / "skills_work"
            self.assertNotIn("ANTHROPIC_API_KEY", env)
            self.assertNotIn("CLAUDECODE", env)
            self.assertEqual(Path(env["PATH"].split(os.pathsep)[0]), skill_runner.python_dir(data))
            self.assertTrue(env["PATH"].endswith("C:/Windows"))
            for key in ("HF_HOME", "UV_CACHE_DIR", "PIP_CACHE_DIR", "PLAYWRIGHT_BROWSERS_PATH", "TEMP", "TMP"):
                self.assertEqual(Path(env[key]).parent, work / "cache", key)
            self.assertEqual(Path(env["FACELESS_HOME"]), work / "faceless-home")

    def test_tokens_and_the_final_answer(self):
        tokens = skill_runner.tokens_of({"usage": {"input_tokens": 4, "cache_read_input_tokens": 10,
                                                   "cache_creation_input_tokens": 6, "output_tokens": 9}})
        self.assertEqual(tokens, {"input": 20, "output": 9, "cache_read": 10, "cache_write": 6})
        self.assertIsNone(skill_runner.final_answer("no json here"))
        self.assertEqual(skill_runner.final_answer('All done.\n```\n{"files": ["a.mp4"], "style": "x"}\n```')
                         ["files"], ["a.mp4"])


class RunTests(Base):
    def test_a_run_gives_the_finished_video_tokens_and_progress(self):
        heard = []
        meter = ai_providers.UsageMeter()
        with ai_providers.metering(meter):
            result = self.run_skill(progress=heard.append, timeout=120)
        self.assertTrue(result.ok)
        self.assertEqual([path.name for path in result.files], ["water-day.mp4"])
        self.assertEqual(result.style, "deep-dive")
        self.assertEqual(result.tokens, {"input": 6350, "output": 210, "cache_read": 5000, "cache_write": 300})
        self.assertEqual(meter.records[0]["input"], 6350)
        self.assertEqual(meter.records[0]["purpose"], "the faceless-shorts skill")
        seen = json.loads((result.job / "seen.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(seen["cwd"]), result.job)
        self.assertEqual(result.job.parent.parent, self.data / "skills_work")
        self.assertIn("Use the faceless-shorts skill", seen["request"])
        self.assertIn(f"--dir \"{result.job}\"", seen["request"])
        self.assertFalse(seen["api_key"])
        self.assertEqual(Path(seen["streamclips"]), self.data / "skills_work" / "StreamClips")
        self.assertEqual(Path(seen["faceless"]), self.data / "skills_work" / "faceless-home")
        self.assertIn("dontAsk", seen["argv"])
        self.assertTrue(any("Using the skill faceless-shorts" in line for line in heard))
        self.assertTrue(any("Running: Setting up" in line for line in heard))
        self.assertTrue((result.job / "log.txt").is_file())
        self.assertTrue((result.job / "events.jsonl").is_file())
        used = "\n".join(result.used_lines())
        self.assertIn("Faceless Shorts (Nafay 3D)", used)
        self.assertIn("deep-dive", used)
        self.assertIn("6,350 read", used)
        self.assertIn("Time:", used)

    def test_the_video_to_edit_is_copied_into_the_job_folder(self):
        video = self.root / "my talk.mp4"
        video.write_bytes(b"video")
        with mock.patch.dict(os.environ, {"FAKE_MODE": "ok"}), mock.patch.object(skill_runner, "ensure_python"):
            result = skill_runner.video_edit(video, "tight pace", data_dir=self.data, source=self.zips, exe=self.exe)
        seen = json.loads((result.job / "seen.json").read_text(encoding="utf-8"))
        self.assertTrue((result.job / "my talk.mp4").is_file())
        self.assertIn(str(result.job / "my talk.mp4"), seen["request"])
        self.assertNotIn(str(video), seen["request"])
        self.assertIn("Use the ai-video-editor skill", seen["request"])

    @unittest.skipUnless(os.name == "nt", "the process tree is checked with Windows calls")
    def test_cancel_ends_the_whole_process_tree(self):
        cancel = threading.Event()
        found = {}

        def watch():
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                for pids in (self.data / "skills_work" / "jobs").glob("*/pids.txt"):
                    text = pids.read_text(encoding="utf-8").split()
                    if len(text) == 2:
                        found["pids"] = [int(value) for value in text]
                        cancel.set()
                        return
                time.sleep(0.1)
            cancel.set()
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        with self.assertRaises(InterruptedError):
            self.run_skill("hang", cancel=cancel, timeout=120)
        watcher.join(5)
        self.assertIn("pids", found)
        deadline = time.monotonic() + 10
        while any(_alive(pid) for pid in found["pids"]) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse([pid for pid in found["pids"] if _alive(pid)], "a process of the run is still running")

    def test_the_time_cap_stops_the_run_with_the_log(self):
        with self.assertRaises(skill_runner.SkillError) as caught:
            self.run_skill("hang", timeout=3)
        self.assertIn("longer than", str(caught.exception))
        self.assertIn("Using the skill faceless-shorts", str(caught.exception))

    def test_a_video_made_before_the_time_cap_is_kept(self):
        """IMG_7232, 21 Nov 2026: final.mp4 was written and the cap came during the frame check."""
        video = self.root / "late.mp4"
        subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=0x404040:s=64x36:r=30:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
                       check=True)
        with mock.patch.dict(os.environ, {"FAKE_VIDEO": str(video)}):
            result = self.run_skill("late", timeout=4)
        self.assertTrue(result.ok)
        self.assertEqual([path.name for path in result.files], ["water-day.mp4"])
        self.assertIn("already made", result.summary)
        self.assertTrue((result.job / "result.json").is_file())

    def test_a_half_written_video_at_the_time_cap_is_not_kept(self):
        with self.assertRaises(skill_runner.SkillError) as caught:
            self.run_skill("late-broken", timeout=4)
        self.assertIn("longer than", str(caught.exception))

    def test_a_failure_gives_the_last_lines_of_the_log(self):
        with self.assertRaises(skill_runner.SkillError) as caught:
            self.run_skill("fail", timeout=120)
        words = str(caught.exception)
        self.assertIn("Chrome was not found", words)
        self.assertIn("step 20 done", words)
        self.assertNotIn("step 2 done", words)  # Only the last lines.
        self.assertIn("log.txt", words)

    def test_claude_codes_own_error_in_words(self):
        with self.assertRaises(skill_runner.SkillError) as caught:
            self.run_skill("limit", timeout=120)
        self.assertIn("usage limit is reached", str(caught.exception))

    def test_a_skill_that_is_not_installed_and_has_no_zip(self):
        with self.assertRaises(skill_runner.SkillError) as caught:
            self.run_skill(source=self.root / "nowhere")
        self.assertIn("not installed", str(caught.exception))


class ImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from media_engine import discover_tools
        cls._temp = tempfile.TemporaryDirectory(prefix="cutroom-skill-import-")
        cls.video = Path(cls._temp.name) / "water-day.mp4"
        ffmpeg = discover_tools()[0]
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=360x640:r=30:d=1", "-f", "lavfi",
                        "-i", "sine=f=440:d=1", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        str(cls.video)], check=True, capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    @classmethod
    def tearDownClass(cls):
        cls._temp.cleanup()

    def policy(self, status="ok"):
        policy = mock.Mock()
        policy.check_file.return_value = Verdict(status, 0.0)
        return policy

    def test_each_video_becomes_a_new_sequence_in_one_undo_step(self):
        editor = Editor(Project.new("Talk"))
        before = editor.project.sequence_name
        policy = self.policy()
        made, left_out = skill_runner.import_results(editor, [self.video], title="Faceless Shorts", policy=policy)
        policy.check_file.assert_called_once_with(self.video, media_type="Video")
        self.assertEqual(made, ["Faceless Shorts - water-day"])
        self.assertEqual(left_out, [])
        project = editor.project
        self.assertEqual(project.sequence_name, "Faceless Shorts - water-day")
        self.assertEqual((project.width, project.height, project.fps), (360, 640, 30))
        self.assertEqual(len(project.clips), 1)
        self.assertEqual(project.clips[0].start_ms, 0)
        self.assertEqual(project.track(project.clips[0].track_id).kind, "Video")
        self.assertIn(before, project.sequence_names)
        editor.undo()  # One undo takes all of it back.
        self.assertEqual(editor.project.sequence_names, [before])
        self.assertEqual(editor.project.sources, [])

    def test_a_blocked_file_is_left_out(self):
        editor = Editor(Project.new("Talk"))
        made, left_out = skill_runner.import_results(editor, [self.video], title="X", policy=self.policy("blocked"))
        self.assertEqual(made, [])
        self.assertEqual(left_out, ["water-day.mp4: the content check blocked it"])
        self.assertEqual(len(editor.project.sequence_names), 1)

    def test_import_result_fills_what_vidu_used(self):
        editor = Editor(Project.new("Talk"))
        result = skill_runner.SkillResult("faceless-shorts", True, files=[self.video], style="inside-out",
                                          tokens={"input": 10, "output": 2, "cache_read": 0, "cache_write": 0},
                                          seconds=125, model="opus")
        skill_runner.import_result(editor, result, policy=self.policy())
        used = result.used_lines()
        self.assertIn("- New sequence(s): Faceless Shorts - water-day.", used)
        self.assertIn("- Time: 2 min 5 s.", used)
        self.assertIn("- Its style: inside-out.", used)


class CommandLineTests(unittest.TestCase):
    def test_the_skill_sub_command(self):
        import cutroom_cli
        result = skill_runner.SkillResult("faceless-shorts", True, files=[Path("C:/x/short.mp4")], style="deep-dive",
                                          seconds=60, model="opus")
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(skill_runner, "faceless_short", return_value=result) as made, \
                mock.patch("sys.stdout", new_callable=lambda: __import__("io").StringIO()) as out:
            code = cutroom_cli.main(["skill", "faceless-shorts", "water for a day", "--style", "deep-dive",
                                     "--data", folder])
        self.assertEqual(code, 0)
        self.assertEqual(made.call_args.args, ("water for a day", "deep-dive"))
        self.assertEqual(made.call_args.kwargs["data_dir"], Path(folder))
        report = json.loads(out.getvalue())
        self.assertEqual(report["files"], [str(Path("C:/x/short.mp4"))])
        self.assertEqual(report["used"][0], "What Vidu used:")

    def test_the_video_editor_needs_a_video(self):
        import cutroom_cli
        with mock.patch("sys.stdout", new_callable=lambda: __import__("io").StringIO()):
            self.assertEqual(cutroom_cli.main(["skill", "ai-video-editor", "tight"]), 2)


class RouteTests(unittest.TestCase):
    """run_route: the Vidu chat's words (edit_brief.skill_route) to the right skill with the right values."""

    def run_route(self, words, video=None):
        import edit_brief
        result = skill_runner.SkillResult("x", True)
        with mock.patch.object(skill_runner, "faceless_short", return_value=result) as faceless, \
                mock.patch.object(skill_runner, "stream_clips", return_value=result) as clips, \
                mock.patch.object(skill_runner, "video_edit", return_value=result) as edit:
            skill_runner.run_route(edit_brief.skill_route(words), data_dir="D:/data", video=video, progress=print)
        return faceless, clips, edit

    def test_a_faceless_short(self):
        faceless, clips, edit = self.run_route("make a faceless short about patience in the tall-tale style, 45 sec")
        faceless.assert_called_once_with("patience", "tall-tale",
                                         "make a faceless short about patience in the tall-tale style, 45 sec",
                                         data_dir="D:/data", seconds=45, progress=print)
        clips.assert_not_called()
        edit.assert_not_called()
        faceless, _clips, _edit = self.run_route("sabr par faceless short banao")
        self.assertEqual(faceless.call_args.kwargs["seconds"], 30)  # The skill's usual length

    def test_clips_from_links_the_long_video_or_a_topic(self):
        _faceless, clips, _edit = self.run_route("make 2 clips from this stream https://x.test/live")
        clips.assert_called_once_with("", ["https://x.test/live"], 2, "make 2 clips from this stream "
                                      "https://x.test/live", data_dir="D:/data", progress=print)
        _faceless, clips, _edit = self.run_route("is lambi video se shorts nikalo", video=Path("D:/v/talk.mp4"))
        self.assertEqual(clips.call_args.args[1:3], ([str(Path("D:/v/talk.mp4"))], skill_runner.DEFAULT_CLIPS))
        _faceless, clips, _edit = self.run_route("make 3 clips from GTA 6 streams")
        self.assertEqual(clips.call_args.args[:3], ("GTA 6", [], 3))

    def test_the_ai_video_editor_edits_the_video_on_the_timeline(self):
        _faceless, _clips, edit = self.run_route("nafay skill se edit karo, tight pace", video=Path("D:/v/talk.mp4"))
        edit.assert_called_once_with(Path("D:/v/talk.mp4"), "nafay skill se edit karo, tight pace",
                                     data_dir="D:/data", progress=print)
        with self.assertRaisesRegex(ValueError, "no video on the timeline"):
            self.run_route("nafay skill se edit karo")


if __name__ == "__main__":
    unittest.main()
