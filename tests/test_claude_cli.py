"""Claude through the Claude Code CLI (claude_cli.py; owner's decision 71, 17 Nov 2026).

- Finding claude.exe: the path typed in Model Settings, PATH (an npm shim is never run itself: its native exe is),
  the native installer's .local\\bin, npm's node_modules, the newest VS Code extension; plain words when none.
- The command line: -p, JSON output, no tools, no permission prompts, safe mode, no MCP, no saved session, the
  system text (moved into the request when the line would pass Windows' limit); no API key in its environment.
- The answer: Claude Code's JSON result read, the JSON object checked against the schema, one correction request.
- Errors in words: not installed, not signed in, signed in with an API key, the usage limit, busy, no answer in
  time; Cancel ends the program; frames are read with the Read tool only, in Claude's own folder.
- Money: a $0 provider that still leaves the PC (consent), counted at $0 by the budget guard.

No real claude program runs and nothing reaches the network: proc_guard.popen / proc_guard.run are replaced by
stand-ins that answer the way Claude Code 2.1.326 does, and sockets refuse to connect."""

import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import ai_budget
import ai_providers
import claude_cli
import proc_guard
from ai_providers import ProviderError

SCHEMA = {"type": "object", "additionalProperties": False,
          "properties": {"title": {"type": "string"}, "count": {"type": "integer"},
                         "steps": {"type": "array", "items": {"type": "object", "required": ["cmd"],
                                                              "properties": {"cmd": {"type": "string"}}}}},
          "required": ["title", "count"]}
ANSWER = {"title": "Bayan", "count": 3, "steps": [{"cmd": "split_clip"}]}
SIGNED_IN = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max"}


def result(text="", *, is_error=False, subtype="success", **more) -> bytes:
    """Claude Code's --output-format json result."""
    data = {"type": "result", "subtype": subtype, "is_error": is_error, "result": text, "session_id": "s",
            "total_cost_usd": 0.42, "usage": {"input_tokens": 100, "cache_read_input_tokens": 20,
                                              "cache_creation_input_tokens": 5, "output_tokens": 40}, **more}
    return json.dumps(data).encode("utf-8")


class FakeProcess:
    """A started Claude Code: answers communicate() with (stdout, stderr), or - ``hold`` - waits until killed."""

    def __init__(self, command, kwargs, stdout=b"", stderr=b"", code=0, hold=False):
        self.args, self.kwargs = command, kwargs
        self._stdout, self._stderr, self._code, self._hold = stdout, stderr, code, hold
        self.input = None
        self.returncode = None
        self.killed = threading.Event()

    def communicate(self, data=None, timeout=None):
        self.input = data
        if self._hold:
            self.killed.wait(10)
            self.returncode = 1
            return b"", b""
        self.returncode = self._code
        return self._stdout, self._stderr

    def kill(self):
        self.killed.set()


class Stand(unittest.TestCase):
    """A claude.exe file in a temporary folder (typed as the address), the stand-ins, and no network."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.exe = self.folder / "claude.exe"
        self.exe.write_bytes(b"")
        self.answers: list[dict] = []   # What each popen answers, in order.
        self.processes: list[FakeProcess] = []
        self.status = dict(SIGNED_IN)
        self.status_calls: list = []
        for patcher in (mock.patch.object(proc_guard, "popen", side_effect=self._popen),
                        mock.patch.object(proc_guard, "run", side_effect=self._run),
                        mock.patch.object(claude_cli, "_SIGNED_IN", set()),
                        mock.patch.object(socket.socket, "connect", side_effect=AssertionError("network")),
                        mock.patch.object(socket, "create_connection", side_effect=AssertionError("network"))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _popen(self, command, **kwargs):
        process = FakeProcess(command, kwargs, **(self.answers.pop(0) if self.answers else {"stdout": result("{}")}))
        self.processes.append(process)
        return process

    def _run(self, command, **kwargs):
        self.status_calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, json.dumps(self.status).encode("utf-8"), b"")

    def provider(self, model="sonnet"):
        return claude_cli.ClaudeCliProvider(endpoint=str(self.exe), model=model)

    def answer(self, **answer):
        self.answers.append(answer)


# ----------------------------------------------------------------------------- finding claude.exe
class FindExecutableTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.home, self.roaming = self.root / "home", self.root / "roaming"
        self.environ = {"USERPROFILE": str(self.home), "APPDATA": str(self.roaming)}

    def make(self, *parts) -> Path:
        path = self.root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        return path

    def find(self, explicit="", which=None):
        return claude_cli.find_executable(explicit, environ=self.environ, which=which or (lambda _name: None))

    def test_the_typed_path_wins_a_file_or_its_folder(self):
        typed = self.make("tools", "claude.exe")
        self.make("home", ".local", "bin", "claude.exe")
        self.assertEqual(self.find(str(typed)), str(typed))
        self.assertEqual(self.find(f'"{typed.parent}"'), str(typed))

    def test_a_typed_path_that_is_not_there_says_so_and_does_not_look_elsewhere(self):
        self.make("home", ".local", "bin", "claude.exe")
        with self.assertRaises(ProviderError) as caught:
            self.find(str(self.root / "missing" / "claude.exe"))
        self.assertIn("not found at the address", str(caught.exception))

    def test_an_exe_on_path_comes_first(self):
        on_path = self.make("bin", "claude.exe")
        self.make("home", ".local", "bin", "claude.exe")
        self.assertEqual(self.find(which=lambda name: str(on_path) if name == "claude" else None), str(on_path))

    def test_an_npm_shim_on_path_is_never_run_its_native_exe_is(self):
        shim = self.make("roaming", "npm", "claude.cmd")
        native = self.make("roaming", "npm", "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
        found = self.find(which=lambda _name: str(shim))
        self.assertEqual(found, str(native))
        self.assertFalse(found.lower().endswith(".cmd"))

    def test_a_shim_without_its_exe_falls_through_to_the_native_installer(self):
        shim = self.make("other", "claude.cmd")
        installed = self.make("home", ".local", "bin", "claude.exe")
        self.assertEqual(self.find(which=lambda _name: str(shim)), str(installed))

    def test_npm_install_found_without_path(self):
        native = self.make("roaming", "npm", "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
        self.assertEqual(self.find(), str(native))

    def test_the_newest_vs_code_extension_by_version_number(self):
        base = ("home", ".vscode", "extensions")
        self.make(*base, "anthropic.claude-code-2.1.9-win32-x64", "resources", "native-binary", "claude.exe")
        newest = self.make(*base, "anthropic.claude-code-2.1.325-win32-x64", "resources", "native-binary",
                           "claude.exe")
        self.assertEqual(self.find(), str(newest))  # 325 > 9 as numbers, though "9" > "3" as text.

    def test_nothing_installed_says_so_in_words(self):
        with self.assertRaises(ProviderError) as caught:
            self.find()
        self.assertIn("Claude Code is not installed", str(caught.exception))
        self.assertIn("Qwen", str(caught.exception))


# ----------------------------------------------------------------------------- the command line
class CommandTests(unittest.TestCase):
    def test_the_flags_checked_against_claude_help(self):
        command, before = claude_cli.build_command("C:/x/claude.exe", "sonnet", "SYSTEM TEXT")
        self.assertEqual(before, "")
        self.assertEqual(command[0], "C:/x/claude.exe")
        self.assertIn("-p", command)
        self.assertEqual(command[command.index("--output-format") + 1], "json")
        self.assertEqual(command[command.index("--model") + 1], "sonnet")
        self.assertEqual(command[command.index("--tools") + 1], "")  # "" is "no tools" (claude --help).
        self.assertTrue(command[command.index("--tools") + 2].startswith("--"))  # The tool list ends there.
        self.assertEqual(command[command.index("--permission-prompts") + 1], "none")
        for flag in ("--safe-mode", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
            self.assertIn(flag, command)
        self.assertEqual(command[-1], "--system-prompt=SYSTEM TEXT")
        for unwanted in ("--dangerously-skip-permissions", "--bare", "--allow-dangerously-skip-permissions"):
            self.assertNotIn(unwanted, command)

    def test_a_continued_answer_is_read_whole_not_only_its_last_part(self):
        # 1 Dec 2026: two story pages came back as their last 3-4 kB (one began inside a line: "Playing(false); } }").
        # Claude reached its output limit, Claude Code continued the answer in a second message, and the result held
        # only that second part. --verbose lists every message; the answer is all of their text, in order.
        command, _before = claude_cli.build_command("C:/x/claude.exe", "opus", "S")
        self.assertIn("--verbose", command)
        first, second = "<!DOCTYPE html><html><body><script>function a() { set", "Playing(false); }</script></html>"
        messages = [{"type": "system", "subtype": "init"},
                    {"type": "assistant", "message": {"id": "m1", "content": [{"type": "thinking", "thinking": "x"},
                                                                             {"type": "text", "text": first}]}},
                    {"type": "user", "message": {"content": [{"type": "text", "text": "Resume directly."}]}},
                    {"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": second}]}},
                    json.loads(result(second))]
        answer, tokens = claude_cli.read_result(json.dumps(messages).encode("utf-8"), b"", 0)
        self.assertEqual(answer, first + second)
        self.assertEqual(tokens["output"], 40)
        # One message: the result as it is; a plain JSON result (no list) too.
        one = [messages[0], messages[3], json.loads(result(second))]
        self.assertEqual(claude_cli.read_result(json.dumps(one).encode("utf-8"), b"", 0)[0], second)
        self.assertEqual(claude_cli.read_result(result("plain"), b"", 0)[0], "plain")

    def test_a_system_text_too_long_for_windows_goes_into_the_request(self):
        system = "Rule. " * 8000  # 48 000 characters: past Windows' 32 767 for a whole command line.
        command, before = claude_cli.build_command("C:/x/claude.exe", "opus", system)
        self.assertLessEqual(len(subprocess.list2cmdline(command)), claude_cli.ARG_LIMIT)
        self.assertEqual(command[-1], f"--system-prompt={claude_cli.SHORT_SYSTEM}")
        self.assertTrue(before.startswith("<instructions>\n") and system in before)

    def test_no_api_key_reaches_claude_code(self):
        env = claude_cli.child_env({"PATH": "p", "ANTHROPIC_API_KEY": "sk-ant-1", "anthropic_auth_token": "t",
                                    "CLAUDECODE": "1", "USERPROFILE": "u"})
        self.assertEqual(env, {"PATH": "p", "USERPROFILE": "u"})

    def test_the_request_carries_the_schema(self):
        text = claude_cli.request_text("Plan the talk.", SCHEMA, "plan")
        self.assertTrue(text.startswith("Plan the talk."))
        self.assertIn(json.dumps(SCHEMA), text)
        self.assertIn("one JSON object only", text)


# ----------------------------------------------------------------------------- the schema check
class SchemaTests(unittest.TestCase):
    def test_a_good_answer_has_no_problems(self):
        self.assertEqual(claude_cli.schema_problems(ANSWER, SCHEMA), [])

    def test_each_kind_of_problem_is_named_with_its_place(self):
        problems = claude_cli.schema_problems({"title": 5, "count": True, "extra": 1, "steps": [{}]}, SCHEMA)
        self.assertIn("$.title should be string, not int", problems)
        self.assertIn("$.count should be integer, not bool", problems)  # A bool is not a number in JSON.
        self.assertIn("$.extra is not allowed", problems)
        self.assertIn("$.steps[0].cmd is missing", problems)
        self.assertEqual(claude_cli.schema_problems({"count": 1}, SCHEMA), ["$.title is missing"])
        self.assertTrue(claude_cli.schema_problems("x", {"enum": ["a", "b"]}))
        self.assertEqual(claude_cli.schema_problems(2, {"anyOf": [{"type": "string"}, {"type": "integer"}]}), [])


# ----------------------------------------------------------------------------- requests through proc_guard
class RequestTests(Stand):
    def test_an_answer_comes_back_as_the_object_through_proc_guard(self):
        self.answer(stdout=result(json.dumps(ANSWER)))
        provider = self.provider()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-ant-secret"}):
            value = provider.complete_json("SYSTEM", "Plan the talk.", SCHEMA)
        self.assertEqual(value, ANSWER)
        self.assertEqual(len(self.processes), 1)
        process = self.processes[0]
        self.assertEqual(process.args[0], str(self.exe))
        self.assertEqual(process.args[-1], "--system-prompt=SYSTEM")
        self.assertNotIn("Plan the talk.", " ".join(process.args))  # The request goes on stdin, not the line.
        sent = process.input.decode("utf-8")
        self.assertTrue(sent.startswith("Plan the talk."))
        self.assertIn(json.dumps(SCHEMA), sent)
        self.assertEqual(process.kwargs["stdin"], subprocess.PIPE)
        self.assertNotIn("ANTHROPIC_API_KEY", process.kwargs["env"])
        self.assertNotEqual(Path(process.kwargs["cwd"]).resolve(), Path.cwd().resolve())  # Not the project folder.
        self.assertIn("cutroom-claude-", process.kwargs["cwd"])
        self.assertEqual(provider.last_usage, {"input": 125, "output": 40})  # Tokens, not Claude Code's notional $.
        self.assertEqual(self.status_calls[0][0][1:], ["auth", "status", "--json"])

    def test_urdu_and_arabic_go_as_utf8(self):
        self.answer(stdout=result(json.dumps({"title": "بیان", "count": 1})))
        value = self.provider().complete_json("S", "اردو ترجمہ", SCHEMA)
        self.assertEqual(value["title"], "بیان")
        self.assertTrue(self.processes[0].input.decode("utf-8").startswith("اردو ترجمہ"))

    def test_a_code_fence_a_message_list_and_a_checked_object_are_read(self):
        self.answer(stdout=result("```json\n" + json.dumps(ANSWER) + "\n```"))
        listed = [{"type": "system"}, json.loads(result(json.dumps(ANSWER)))]
        self.answer(stdout=json.dumps(listed).encode("utf-8"))
        self.answer(stdout=result("", structured_output=ANSWER))
        provider = self.provider()
        for _ in range(3):
            self.assertEqual(provider.complete_json("S", "P", SCHEMA), ANSWER)

    def test_a_wrong_answer_is_sent_back_once_with_its_problems(self):
        self.answer(stdout=result(json.dumps({"title": "Bayan"})))
        self.answer(stdout=result(json.dumps(ANSWER)))
        provider = self.provider()
        self.assertEqual(provider.complete_json("S", "Plan it.", SCHEMA), ANSWER)
        self.assertEqual(len(self.processes), 2)
        again = self.processes[1].input.decode("utf-8")
        self.assertIn("$.count is missing", again)
        self.assertIn('{"title": "Bayan"}', again)
        self.assertTrue(again.startswith("Plan it."))
        self.assertEqual(provider.last_usage, {"input": 250, "output": 80})  # Both runs counted.

    def test_still_wrong_after_one_correction_is_an_error_not_a_third_try(self):
        self.answer(stdout=result("I cannot do that."))
        self.answer(stdout=result(json.dumps({"title": 1, "count": 1})))
        with self.assertRaises(ProviderError) as caught:
            self.provider().complete_json("S", "P", SCHEMA)
        self.assertEqual(len(self.processes), 2)
        self.assertTrue(caught.exception.retryable)
        self.assertIn("did not follow the form", str(caught.exception))

    def test_sign_in_is_read_once_per_run_but_test_connection_reads_it_again(self):
        self.answer(stdout=result(json.dumps(ANSWER)))
        self.answer(stdout=result(json.dumps(ANSWER)))
        provider = self.provider()
        provider.complete_json("S", "P", SCHEMA)
        provider.complete_json("S", "P", SCHEMA)
        self.assertEqual(len(self.status_calls), 1)
        self.assertEqual(provider.models(timeout=10), list(claude_cli.MODELS))
        self.assertEqual(len(self.status_calls), 2)
        self.assertEqual(len(self.processes), 2)  # Test Connection sends no request.

    def test_progress_says_it_is_working_while_claude_writes(self):
        self.answer(hold=True)
        heard = []
        cancel = threading.Event()

        def progress(*args):
            heard.append(args)
            cancel.set()
        with mock.patch.object(claude_cli, "PROGRESS_EVERY_S", 0.0), self.assertRaises(InterruptedError):
            self.provider().complete_json("S", "P", SCHEMA, progress=progress, cancel_event=cancel)
        self.assertEqual(heard[0][:3], ("working", 0, 0))

    def test_complete_text_gives_plain_text_and_counts_tokens_as_complete_json_does(self):
        """A story's page is asked as plain text (story_maker): no schema in the request, the answer as it is,
        the tokens in the edit's meter (with the cached ones), last_usage for the budget guard."""
        page = "<!DOCTYPE html><html><body>بیان</body></html>"
        self.answer(stdout=result(page))
        self.answer(stdout=result(json.dumps(ANSWER)))
        provider = self.provider(model="opus")
        meter = ai_providers.UsageMeter()
        with ai_providers.metering(meter), ai_providers.purpose("the story"):
            answer = provider.complete_text("SYSTEM", "Write the page.", timeout=60)
        self.assertEqual(answer, page)
        sent = self.processes[0].input.decode("utf-8")
        self.assertEqual(sent, "Write the page.")
        self.assertNotIn("schema", sent)
        self.assertEqual(self.processes[0].args[-1], "--system-prompt=SYSTEM")
        self.assertEqual(provider.last_usage, {"input": 125, "output": 40})
        self.assertEqual(provider.last_tokens, {"input": 125, "output": 40, "cache_read": 20, "cache_write": 5})
        self.assertEqual(len(meter.records), 1)
        self.assertEqual({key: meter.records[0][key] for key in ("purpose", "provider", "model", "input", "output",
                                                                  "cache_read", "cache_write")},
                         {"purpose": "the story", "provider": "claude_cli", "model": "opus", "input": 125,
                          "output": 40, "cache_read": 20, "cache_write": 5})
        with ai_providers.metering(meter):  # complete_json counts the same way
            provider.complete_json("SYSTEM", "Plan it.", SCHEMA)
        self.assertEqual({key: meter.records[1][key] for key in ("input", "output", "cache_read", "cache_write")},
                         {"input": 125, "output": 40, "cache_read": 20, "cache_write": 5})

    def test_a_whole_page_may_use_more_output_tokens_and_the_owners_own_setting_is_kept(self):
        # 28 Nov 2026: a 91 kB Storybook page was cut off at Claude Code's default output limit (only its tail came).
        self.answer(stdout=result("<!DOCTYPE html><html></html>"))
        self.answer(stdout=result(json.dumps(ANSWER)))
        provider = self.provider(model="opus")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CLAUDE_CODE_MAX_OUTPUT_TOKENS", None)
            provider.complete_text("S", "Write the page.")
            provider.complete_json("S", "Plan it.", SCHEMA)
        self.assertEqual(self.processes[0].kwargs["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], "64000")
        self.assertNotIn("CLAUDE_CODE_MAX_OUTPUT_TOKENS", self.processes[1].kwargs["env"], "A plan keeps the default")
        self.answer(stdout=result("<!DOCTYPE html><html></html>"))
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": "32000"}):
            provider.complete_text("S", "Write the page.")
        self.assertEqual(self.processes[2].kwargs["env"]["CLAUDE_CODE_MAX_OUTPUT_TOKENS"], "32000")

    def test_complete_text_takes_frames_cancel_and_a_light_model(self):
        frame = self.folder / "still.png"
        frame.write_bytes(b"png")
        self.answer(stdout=result("OK"))
        provider = self.provider(model="opus")
        with ai_providers.purpose("a look", light=True):
            self.assertEqual(provider.complete_text("S", "Look.", images=[frame]), "OK")
        process = self.processes[0]
        self.assertIn("frame_01.png", process.input.decode("utf-8"))
        self.assertEqual(process.args[process.args.index("--tools") + 1], "Read")
        self.assertEqual(process.args[process.args.index("--model") + 1], "sonnet")
        with self.assertRaisesRegex(ProviderError, "missing"):
            provider.complete_text("S", "Look.", images=[self.folder / "gone.png"])
        self.answer(hold=True)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(InterruptedError):
            provider.complete_text("S", "P", cancel_event=cancel)


# ----------------------------------------------------------------------------- errors in plain words
class ErrorTests(Stand):
    def assert_says(self, words, *, retryable=None, **answer):
        self.answer(**answer)
        with self.assertRaises(ProviderError) as caught:
            self.provider().complete_json("S", "P", SCHEMA)
        self.assertIn(words, str(caught.exception))
        if retryable is not None:
            self.assertEqual(caught.exception.retryable, retryable)
        return str(caught.exception)

    def test_not_installed_sends_nothing(self):
        provider = claude_cli.ClaudeCliProvider(endpoint=str(self.folder / "gone" / "claude.exe"))
        with self.assertRaises(ProviderError):
            provider.complete_json("S", "P", SCHEMA)
        self.assertEqual((self.processes, self.status_calls), ([], []))

    def test_signed_out_found_before_sending(self):
        self.status = {"loggedIn": False}
        with self.assertRaises(ProviderError) as caught:
            self.provider().complete_json("S", "P", SCHEMA)
        self.assertEqual(str(caught.exception), claude_cli.SIGN_IN_WORDS)
        self.assertEqual(self.processes, [])

    def test_signed_in_with_an_api_key_is_refused_no_silent_paid_use(self):
        self.status = {"loggedIn": True, "authMethod": "api_key", "apiKeySource": "ANTHROPIC_API_KEY"}
        with self.assertRaises(ProviderError) as caught:
            self.provider().complete_json("S", "P", SCHEMA)
        self.assertIn("not with your Claude subscription", str(caught.exception))
        self.assertEqual(self.processes, [])

    def test_signed_out_said_by_the_request_itself(self):
        said = self.assert_says("not signed in", stdout=result("Not logged in · Please run /login", is_error=True),
                                code=1)
        self.assertIn("/login", said)

    def test_the_usage_limit_with_its_reset_time(self):
        at = 1763380800
        expected = time.strftime("%H:%M", time.localtime(at))
        said = self.assert_says("usage limit is reached", retryable=False,
                                stdout=result(f"Claude AI usage limit reached|{at}", is_error=True), code=1)
        self.assertIn(f"resets at {expected}", said)
        said = self.assert_says("usage limit is reached",
                                stdout=result("You've hit your limit · resets 3pm", is_error=True), code=1)
        self.assertIn("resets 3pm", said)
        self.assertIn("Qwen", said)  # Never a silent fallback: the owner is told what he may choose.

    def test_busy_is_worth_trying_again(self):
        self.assert_says("busy", retryable=True,
                         stdout=result("API Error: 529 Overloaded", is_error=True), code=1)

    def test_a_crash_with_words_only_on_stderr(self):
        self.assert_says("Claude Code could not answer: error: unknown option",
                         stderr=b"error: unknown option '--foo'", code=1)
        self.assert_says("without an answer", code=3)

    def test_no_answer_in_time_ends_the_program(self):
        self.answer(hold=True)
        started = time.monotonic()
        with self.assertRaises(ProviderError) as caught:
            self.provider().complete_json("S", "P", SCHEMA, timeout=0.3)
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn("did not answer within", str(caught.exception))
        self.assertTrue(caught.exception.retryable)
        self.assertTrue(self.processes[0].killed.is_set())

    def test_cancel_ends_the_program_at_once(self):
        self.answer(hold=True)
        cancel = threading.Event()
        threading.Timer(0.2, cancel.set).start()
        started = time.monotonic()
        with self.assertRaises(InterruptedError):
            self.provider().complete_json("S", "P", SCHEMA, cancel_event=cancel)
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(self.processes[0].killed.is_set())

    def test_claude_looks_at_the_frames_itself_with_the_read_tool_only(self):
        """The owner, 17 Nov 2026: Claude (CLI) chosen, so Claude itself looks at the pictures (not Qwen). The frames
        are copied into its own empty folder; Read is its only tool; at most 8 frames."""
        frames = []
        for number in range(10):
            frame = self.folder / f"shot{number}.png"
            frame.write_bytes(b"picture" + bytes([number]))
            frames.append(frame)
        seen = {}
        original = self._popen

        def popen(command, **kwargs):
            folder = Path(kwargs["cwd"])
            seen["files"] = sorted(item.name for item in folder.iterdir())
            seen["first"] = (folder / "frame_01.png").read_bytes()
            return original(command, **kwargs)
        provider = self.provider()
        self.assertTrue(provider.supports_images)
        self.answer(stdout=result(json.dumps(ANSWER)))
        with mock.patch.object(proc_guard, "popen", side_effect=popen):
            self.assertEqual(provider.complete_json("S", "P", SCHEMA, images=[str(item) for item in frames]), ANSWER)
        self.assertEqual(seen["files"], [f"frame_{number:02d}.png" for number in range(1, 9)])
        self.assertEqual(seen["first"], b"picture" + bytes([0]))
        command = self.processes[0].args
        self.assertEqual(command[command.index("--tools") + 1], "Read", "Read and nothing else")
        self.assertEqual(command[command.index("--permission-prompts") + 1], "none")
        sent = self.processes[0].input.decode("utf-8")
        self.assertIn("frame_01.png, frame_02.png", sent)
        self.assertIn("Read tool", sent)
        self.assertFalse(Path(self.processes[0].kwargs["cwd"]).exists(), "the copies are gone afterwards")
        with self.assertRaises(ProviderError):
            provider.complete_json("S", "P", SCHEMA, images=[str(self.folder / "gone.jpg")])
        self.assertEqual(len(self.processes), 1, "a missing frame: nothing is sent")
        command, _before = claude_cli.build_command("C:/x/claude.exe", "opus", "S")
        self.assertEqual(command[command.index("--tools") + 1], "", "without frames: no tool at all")

    def test_a_program_that_will_not_start(self):
        with mock.patch.object(proc_guard, "popen", side_effect=OSError("access denied")):
            with self.assertRaises(ProviderError) as caught:
                self.provider().complete_json("S", "P", SCHEMA)
        self.assertIn("could not be started (access denied)", str(caught.exception))


# ----------------------------------------------------------------------------- money and consent
class BudgetTests(Stand):
    def test_it_leaves_the_pc_but_needs_no_key(self):
        self.assertTrue(claude_cli.INFO.leaves_pc)   # So the one-time consent is asked and Local videos skip it.
        self.assertFalse(claude_cli.INFO.needs_key)  # The subscription signs in; no key is stored.

    def test_counted_at_nothing_and_never_stopped_by_the_budget(self):
        guess = ai_budget.estimate("claude_cli", "opus", "S" * 9000, "P" * 9000, SCHEMA)
        self.assertEqual((guess.likely_usd, guess.most_usd), (0.0, 0.0))
        ledger = ai_budget.VideoLedger(self.folder)
        ledger.set_mode("video", "paid", 0.0)  # Even a $0 budget lets it through.
        asked = []
        guard = ai_budget.Guard(ledger, "video", ask=lambda *args: asked.append(args) or ("cancel", None))
        self.answer(stdout=result(json.dumps(ANSWER)))
        guarded = ai_budget.GuardedProvider(self.provider(), guard, "claude_cli", "opus")
        self.assertEqual(guarded.complete_json("S", "P", SCHEMA), ANSWER)
        self.assertEqual(asked, [])
        record = ledger.read("video")
        self.assertEqual(record["spent_usd"], 0.0)
        self.assertEqual(record["requests"][0]["input"], 125)  # Its tokens are still written down.


@unittest.skipUnless("claude_cli" in ai_providers.PROVIDERS, "claude_cli is not registered in ai_providers yet")
class RegisteredTests(unittest.TestCase):
    """The wiring in ai_providers (once the coordinator adds it)."""

    def test_make_gives_this_provider_with_the_same_row(self):
        provider = ai_providers.make("claude_cli", model="sonnet")
        self.assertIsInstance(provider, claude_cli.ClaudeCliProvider)
        self.assertIs(provider.info, ai_providers.PROVIDERS["claude_cli"])
        self.assertTrue(provider.info.leaves_pc)
        self.assertFalse(provider.info.needs_key)

    def test_consent_is_asked_before_text_leaves(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = ai_providers.AISettings(folder, secrets=mock.Mock(get=mock.Mock(return_value="")))
            self.assertFalse(settings.consented("claude_cli"))
            self.assertFalse(ai_providers.ask_consent(settings, "claude_cli", lambda *_: False))
            self.assertTrue(ai_providers.ask_consent(settings, "claude_cli", lambda *_: True))
            self.assertTrue(settings.consented("claude_cli"))

    def test_the_default_stays_off_it_and_a_local_video_never_uses_it(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = ai_providers.AISettings(folder, secrets=mock.Mock(get=mock.Mock(return_value="")))
            self.assertNotEqual(settings.choice("plan")["provider"], "claude_cli")
            settings.choose("plan", "claude_cli", "opus")
            self.assertNotEqual(settings.routed_choice("plan", "local")["provider"], "claude_cli")
            self.assertEqual(settings.routed_choice("plan", "paid")["provider"], "claude_cli")
            settings.choose("plan", "ollama", "qwen3.5:4b")
            # Chosen once, it stays the Paid side's choice although it has no key.
            self.assertEqual(settings.paid_choice()["provider"], "claude_cli")


if __name__ == "__main__":
    unittest.main()
