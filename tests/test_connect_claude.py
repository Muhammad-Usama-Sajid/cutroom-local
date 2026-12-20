"""Connect Claude (research of 13 November 2026, combined report rank 16; report 04 section 2.5): one command writes
Cutroom's MCP server, with the agent kit, into Claude Code's and Claude Desktop's config files - after showing what it
will write and only after a "yes" - keeping every other server, updating an existing Cutroom entry and backing up
each file it changes. Every config file here is a temporary one, never the owner's."""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
import unittest.mock

import cutroom_cli

SCRIPT = str(cutroom_cli.SERVER_SCRIPT).replace("\\", "/")


def never_asked(_question):
    raise AssertionError("nothing to change: the owner is not asked")


class ConnectClaudeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-connect-")
        self.root = Path(self.temporary.name)
        self.code = self.root / "claude.json"
        self.desktop = self.root / "Claude" / "claude_desktop_config.json"
        self.code_data = {"numStartups": 12, "projects": {"C:/work": {"allowedTools": []}},
                          "mcpServers": {
                              "github": {"type": "stdio", "command": "npx", "args": ["-y", "gh-mcp"]},
                              "cutroom": {"type": "stdio", "command": "C:/old/python.exe",
                                          "args": [SCRIPT, "--root", "C:/Videos/CutroomAgent"],
                                          "env": {"KEEP": "1"}}}}
        self.code.write_text(json.dumps(self.code_data, indent=2), encoding="utf-8")
        self.said = []

    def tearDown(self):
        self.temporary.cleanup()

    def connect(self, answer, targets=None, **options):
        asked = []

        def ask(question):
            asked.append(question)
            return answer
        code = cutroom_cli.connect_claude(
            targets or [("Claude Code", self.code, "code"), ("Claude Desktop", self.desktop, "desktop")],
            ask=ask if answer is not None else never_asked, say=self.said.append, python="C:/venv/python.exe",
            **options)
        return code, asked

    def backups(self, path: Path) -> list[Path]:
        return sorted(path.parent.glob(path.name + ".cutroom-backup-*"))

    def test_nothing_is_written_without_a_yes(self):
        before = self.code.read_bytes()
        for answer in ("no", "", "y es", "later"):
            with self.subTest(answer=answer):
                code, asked = self.connect(answer)
                self.assertEqual(code, 1)
                self.assertEqual(len(asked), 1, "asked once for both files")
                self.assertEqual(self.code.read_bytes(), before)
                self.assertFalse(self.desktop.exists())
                self.assertEqual(self.backups(self.code), [])
                self.assertIn("Nothing was written.", self.said)
        shown = "\n".join(self.said)
        self.assertIn("it will update the server 'cutroom'", shown)
        self.assertIn("it will add the server 'cutroom'", shown)
        self.assertIn("The other servers stay as they are: github.", shown)
        self.assertIn("claude mcp add-json --scope user cutroom", shown)

        def eof(_question):
            raise EOFError
        self.assertEqual(cutroom_cli.connect_claude([("Claude Code", self.code, "code")], ask=eof,
                                                    say=self.said.append), 1, "no answer (no terminal) is a no")
        self.assertEqual(self.code.read_bytes(), before)

    def test_yes_updates_the_entry_keeps_the_rest_and_writes_a_backup(self):
        before = self.code.read_text(encoding="utf-8")
        code, _asked = self.connect("yes")
        self.assertEqual(code, 0)
        data = json.loads(self.code.read_text(encoding="utf-8"))
        self.assertEqual(data["mcpServers"]["github"], self.code_data["mcpServers"]["github"])
        self.assertEqual((data["numStartups"], data["projects"]), (12, self.code_data["projects"]))
        entry = data["mcpServers"]["cutroom"]
        self.assertEqual(entry, {"type": "stdio", "command": "C:/venv/python.exe", "env": {"KEEP": "1"},
                                 "args": [SCRIPT, "--all", "--root", "C:/Videos/CutroomAgent"]})
        backups = self.backups(self.code)
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), before)
        desktop = json.loads(self.desktop.read_text(encoding="utf-8"))
        self.assertEqual(desktop, {"mcpServers": {"cutroom": {"command": "C:/venv/python.exe",
                                                              "args": [SCRIPT, "--all"]}}})
        self.assertEqual(self.backups(self.desktop), [], "a new file has nothing to back up")
        again, _asked = self.connect(None)  # Up to date: nothing to ask, nothing written.
        self.assertEqual(again, 0)
        self.assertEqual(len(self.backups(self.code)), 1)
        self.assertIn("already up to date", self.said[-1])

    def test_an_entry_under_another_name_is_found_and_options_are_passed(self):
        self.desktop.parent.mkdir(parents=True)
        self.desktop.write_text(json.dumps({"globalShortcut": "Ctrl+Space", "mcpServers": {
            "video-editor": {"command": "python", "args": [SCRIPT.replace("/", "\\"), "--read-only"]},
            "files": {"command": "node", "args": ["files.js"]}}}), encoding="utf-8")
        code, _asked = self.connect("yes", targets=[("Claude Desktop", self.desktop, "desktop")],
                                    root=self.root / "Agent", log=self.root / "data", read_only=False)
        self.assertEqual(code, 0)
        data = json.loads(self.desktop.read_text(encoding="utf-8"))
        self.assertEqual(set(data["mcpServers"]), {"video-editor", "files"}, "updated under its own name")
        self.assertEqual(data["globalShortcut"], "Ctrl+Space")
        args = data["mcpServers"]["video-editor"]["args"]
        self.assertEqual(args[:2], [SCRIPT, "--all"])
        self.assertNotIn("--read-only", args)
        self.assertEqual(args[args.index("--root") + 1], str((self.root / "Agent").resolve()).replace("\\", "/"))
        self.assertIn("--log", args)
        self.assertEqual(len(self.backups(self.desktop)), 1)

    def test_a_damaged_config_is_never_written(self):
        self.code.write_text("{ not json", encoding="utf-8")
        code, _asked = self.connect(None, targets=[("Claude Code", self.code, "code")])
        self.assertEqual(code, 1)
        self.assertEqual(self.code.read_text(encoding="utf-8"), "{ not json")
        self.assertIn("not valid JSON", self.said[0])

    def test_the_command_line_shows_asks_and_writes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch("builtins.input", return_value="yes") as ask:
            code = cutroom_cli.main(["connect-claude", "--only", "code", "--code-config", str(self.code),
                                     "--root", str(self.root)])
        self.assertEqual(code, 0, out.getvalue())
        ask.assert_called_once()
        entry = json.loads(self.code.read_text(encoding="utf-8"))["mcpServers"]["cutroom"]
        self.assertIn("--all", entry["args"])
        self.assertEqual(entry["args"][entry["args"].index("--root") + 1], str(self.root.resolve()).replace("\\", "/"))
        self.assertIn("Written", out.getvalue())
        self.assertFalse(self.desktop.exists(), "--only code leaves Claude Desktop alone")

    def test_the_guide_names_the_command(self):
        guide = (cutroom_cli.SERVER_SCRIPT.parent / "docs" / "MCP.md").read_text(encoding="utf-8")
        self.assertIn("python cutroom_cli.py connect-claude", guide)
        self.assertIn(".cutroom-backup-", guide)


if __name__ == "__main__":
    unittest.main()
