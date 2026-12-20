"""The opt-in local MCP server (owner's command layer, section 1.6; OWNER_REQUESTS item 88, decision R09): agents
operate Cutroom through the same registered commands, over stdio, with read-only mode and a folder limit. Every
command an agent may use is in its catalog, documented and reachable by its example; the commands the planner keeps
from models (auto_plan.NOT_FOR_MODELS) and extension commands are left out and refused. Every server here uses
temporary data folders, never the owner's."""

import dataclasses
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import auto_plan
import command_catalog
import command_layer
from command_fixtures import FIXTURE_DIR, basic, prepare
from content_policy import ContentPolicy
import mcp_server
from mcp_server import Server
from project import Editor
from project_store import save_new_project

command_catalog.install_commands()
REPO = Path(__file__).resolve().parents[1]
# Parameters whose type the catalog cannot tell an agent (no annotation in project.py and no "kind" in
# command_catalog.py): a ratchet - this list only gets shorter. A new command's parameter needs a type.
UNTYPED = {
    "captions.insert_template": ("payload", "cues"), "clip.enable": ("clip_ids",), "clip.move_many": ("moves",),
    "clip.nudge_many": ("clip_ids",), "clip.remove_many": ("clip_ids",), "layer.group": ("name", "clip_ids"),
    "layer.nest": ("name", "clip_ids"), "layer.parent": ("clip_id", "parent_id", "keep_world"),
    "layer.ungroup": ("group_id",), "media.attach_transcript": ("cues", "words"), "media.label": ("source_ids",),
    "media.move_to_bin": ("source_ids",), "media.protect_ranges": ("ranges",),
    "sequence.motion_blur": ("samples", "angle"), "timeline.extract_many": ("ranges",),
    "title.insert_motion": ("payload", "start_ms"), "track.move": ("track_id", "direction"),
    "transition.add": ("outgoing_id", "incoming_id", "kind", "duration_ms", "alignment"),
    "transition.apply_template": ("clip_id", "payload"),
}


def call(server, name, arguments, ident=3):
    answer = server.handle({"jsonrpc": "2.0", "id": ident, "method": "tools/call",
                            "params": {"name": name, "arguments": arguments}})
    return answer["result"]


def tool_names(server) -> list[str]:
    answer = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    return [tool["name"] for tool in answer["result"]["tools"]]


def text_of(result) -> str:
    return result["content"][0]["text"]


def to_json(value):
    """An example's resolved arguments as an agent writes them: records as JSON objects."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        to_dict = getattr(value, "to_dict", None)
        return to_json(to_dict() if to_dict else dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(key): to_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(item) for item in value]
    return value


class McpServerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-mcp-")
        self.root = Path(self.temporary.name)
        self.data = self.root / "data"
        self.policy = self.root / "policy"
        editor, self.refs = basic()
        self.project = self.root / "talk.cutroom"
        save_new_project(editor.project, self.project)
        self.plan = [{"cmd": "marker.add", "args": {"position_ms": 2500, "name": "From an agent"}, "confidence": 0.9}]
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.close()
        self.temporary.cleanup()

    def server(self, **options) -> Server:
        """A server on this test's own data and content-policy folders (never the owner's)."""
        server = Server(data_dir=options.pop("data_dir", self.data), policy_dir=self.policy, **options)
        self.servers.append(server)
        return server

    def test_handshake_and_tool_list(self):
        server = self.server()
        hello = server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertIn("tools", hello["result"]["capabilities"])
        self.assertIsNone(server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(tool_names(server), ["cutroom_catalog", "cutroom_summary", "cutroom_probe", "cutroom_validate",
                                 "cutroom_dry_run", "cutroom_run"])
        unknown = server.handle({"jsonrpc": "2.0", "id": 9, "method": "resources/list"})
        self.assertEqual(unknown["error"]["code"], -32601)

    def test_catalog_dry_run_and_run(self):
        server = self.server()
        catalog = call(server, "cutroom_catalog", {})
        self.assertIn("## clip.split - Split clip", text_of(catalog))
        dry = json.loads(text_of(call(server, "cutroom_dry_run", {"project": str(self.project), "plan": self.plan})))
        self.assertEqual(dry["changes"], ["Added marker 'From an agent'."])
        self.assertIsNone(dry["saved_to"])
        ran = json.loads(text_of(call(server, "cutroom_run", {"project": str(self.project), "plan": self.plan})))
        self.assertTrue(ran["ok"])
        self.assertTrue(Path(ran["saved_to"]).exists())
        valid = json.loads(text_of(call(server, "cutroom_validate", {"project": ran["saved_to"]})))
        self.assertTrue(valid["ok"])

    def test_read_only_and_folder_limit(self):
        read_only = self.server(read_only=True)
        self.assertNotIn("cutroom_run", tool_names(read_only))
        refused = call(read_only, "cutroom_run", {"project": str(self.project), "plan": self.plan})
        self.assertTrue(refused["isError"])
        limited = self.server(root=self.root / "elsewhere")
        for name, arguments in (("cutroom_validate", {"project": str(self.project)}),
                                ("cutroom_summary", {"project": str(self.project)}),
                                ("cutroom_probe", {"path": str(self.project)}),
                                ("cutroom_dry_run", {"project": str(self.project), "plan": self.plan})):
            with self.subTest(tool=name):
                outside = call(limited, name, arguments)
                self.assertTrue(outside["isError"])
                self.assertIn("outside the allowed folder", text_of(outside))

    def test_a_run_never_overwrites_the_project_or_an_existing_file(self):
        """cutroom_run promised a NEW file but wrote over the project when "out" named it, and over any existing
        file; now both are refused and the tool says so."""
        server = self.server()
        original = self.project.read_bytes()
        refused = call(server, "cutroom_run", {"project": str(self.project), "plan": self.plan,
                                               "out": str(self.project)})
        self.assertTrue(refused["isError"])
        self.assertIn("never over the project itself", text_of(refused))
        self.assertEqual(self.project.read_bytes(), original)
        first = json.loads(text_of(call(server, "cutroom_run", {"project": str(self.project), "plan": self.plan})))
        saved = Path(first["saved_to"])
        made = saved.read_bytes()
        again = call(server, "cutroom_run", {"project": str(self.project), "plan": self.plan})
        self.assertTrue(again["isError"])
        self.assertIn("exists already", text_of(again))
        self.assertEqual(saved.read_bytes(), made)
        named = call(server, "cutroom_run", {"project": str(self.project), "plan": self.plan, "out": str(saved)})
        self.assertTrue(named["isError"])
        self.assertEqual(saved.read_bytes(), made)
        tools = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
        run_tool = next(tool for tool in tools if tool["name"] == "cutroom_run")
        self.assertIn("never overwritten", run_tool["description"])

    def test_it_speaks_json_rpc_over_stdio(self):
        messages = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
        process = subprocess.run([sys.executable, "-B", str(REPO / "mcp_server.py"), "--read-only"],
                                 input="\n".join(json.dumps(m) for m in messages) + "\n", capture_output=True,
                                 text=True, timeout=120, cwd=REPO,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        answers = [json.loads(line) for line in process.stdout.splitlines() if line.strip()]
        self.assertEqual([a["id"] for a in answers], [1, 2], process.stderr[-500:])
        self.assertEqual([tool["name"] for tool in answers[1]["result"]["tools"]],
                         ["cutroom_catalog", "cutroom_summary", "cutroom_probe", "cutroom_validate", "cutroom_dry_run"])

    # ----------------------------------------------------------------- item 88: what an agent is offered
    def test_every_core_command_is_offered_and_documented_or_hidden(self):
        """Each of Cutroom's commands is either in the agents' catalog with a description, a use-when line, typed
        parameters and an example whose arguments are its parameters, or one the planner keeps from models (then
        named under "not offered" with its reason). A new command fails here until it is documented."""
        core = {entry["id"] for entry in command_catalog.ENTRIES}
        hidden = set(auto_plan.NOT_FOR_MODELS)
        self.assertLessEqual(hidden, core, "NOT_FOR_MODELS names a command that does not exist")
        offered = mcp_server.offered_ids()
        self.assertEqual(offered, core - hidden)
        data = json.loads(text_of(call(self.server(), "cutroom_catalog", {"format": "json"})))
        listed = {command["id"]: command for command in data["commands"]}
        self.assertEqual(set(listed), offered)
        # Commands an earlier test registered for an extension (a window test's demo panel) may be in the registry
        # of this process: they are listed as not offered too, but only the core ones are compared here.
        self.assertEqual({item["id"] for item in data["not_offered"] if item["id"] in core}, hidden)
        self.assertTrue(all(len(item["reason"]) > 20 for item in data["not_offered"]))
        untyped = {}
        for command_id, command in sorted(listed.items()):
            with self.subTest(command=command_id):
                for key in ("title", "description", "use_when", "result"):
                    self.assertGreaterEqual(len(command[key].strip()), 4, f"{command_id} has no {key}")
                example = command["example"]
                self.assertIsInstance(example.get("args"), dict, f"{command_id} has no example")
                params = {param["name"]: param for param in command["params"]}
                self.assertLessEqual(set(example["args"]), set(params), "the example names unknown parameters")
                required = {name for name, param in params.items() if param["required"]}
                self.assertLessEqual(required, set(example["args"]), "the example leaves out a required parameter")
                missing = tuple(name for name, param in params.items() if param["type"] == "any")
                if missing:
                    untyped[command_id] = missing
        for command_id, names in untyped.items():
            self.assertLessEqual(set(names), set(UNTYPED.get(command_id, ())),
                                 f"{command_id}: give these parameters a type (annotation or command_catalog kind)")
        markdown = text_of(call(self.server(), "cutroom_catalog", {}))
        headings = set(re.findall(r"^## (\S+) - ", markdown, flags=re.M))
        self.assertEqual(headings, offered)
        self.assertIn("# Not offered to agents", markdown)
        self.assertIn("- project.restore_checkpoint: coming back to an AI checkpoint is the owner's decision", markdown)

    def test_every_offered_command_runs_its_example_through_the_dry_run(self):
        """The example of every command in the agents' catalog, written as JSON as an agent writes it, runs through
        cutroom_dry_run on its fixture saved as a project file: the server reaches every command it offers (the
        template commands too: they need the template library, which the server gave plans only from item 88)."""
        import template_format
        template_format.TemplateStore(self.data / "templates").seed_examples()  # This test's own library.
        server = self.server()
        for command_id in sorted(mcp_server.offered_ids()):
            spec = command_layer.get(command_id)
            with self.subTest(command=command_id):
                editor, args = prepare(spec)
                project = self.root / f"{command_id}.cutroom"
                save_new_project(editor.project, project)
                plan = [{"cmd": command_id, "args": to_json(args)}]
                answer = call(server, "cutroom_dry_run", {"project": str(project), "plan": plan})
                self.assertFalse(answer["isError"], text_of(answer))
                report = json.loads(text_of(answer))
                self.assertTrue(report["steps"][0]["ok"], report["steps"][0].get("error"))
                if spec.example.get("expect", "change") == "change":
                    self.assertTrue(report["changes"], "its example changed nothing")
                self.assertIsNone(report["saved_to"])

    def test_the_owners_commands_are_refused_before_anything_runs(self):
        """An agent never restores a checkpoint and never changes the owner's learned rules, memory, skills or
        template library: every NOT_FOR_MODELS command is refused by cutroom_dry_run and cutroom_run, the whole
        plan with it, and nothing is saved (before item 88 the server ran them all)."""
        server = self.server()
        reasons = {"project.restore_checkpoint": "owner's decision", "template.save": "template library",
                   "template.delete": "template library", "rule.create": "learned rules", "memory.forget": "memory",
                   "skill.enable": "skills", "sequence.delete": "only Cutroom's own tools"}
        for command_id in sorted(auto_plan.NOT_FOR_MODELS):
            for tool in ("cutroom_dry_run", "cutroom_run"):
                with self.subTest(command=command_id, tool=tool):
                    plan = [*self.plan, {"cmd": command_id, "args": {}}]
                    answer = call(server, tool, {"project": str(self.project), "plan": plan})
                    self.assertTrue(answer["isError"])
                    self.assertIn(f"Step 2: {command_id} is not offered to agents", text_of(answer))
                    if command_id in reasons:
                        self.assertIn(reasons[command_id], text_of(answer))
        self.assertEqual(sorted(path.name for path in self.root.glob("*.cutroom")), ["talk.cutroom"])

    def test_an_extension_command_is_neither_listed_nor_run(self):
        """A command an extension registered in the same process (Asset Hub's asset.search goes online) is not
        offered to agents: not in the catalog, named under "not offered", refused in a plan."""
        def ext_probe_mark(self, position_ms: int):
            return self.add_marker(position_ms, "Extension")
        spec = command_layer.CommandSpec("probe.mark", "ext_probe_mark", "Probe mark", "Adds a marker (a test).",
                                         "A test needs an extension command.",
                                         command_layer.params_of(ext_probe_mark), "marker id",
                                         example={"fixture": "basic", "args": {"position_ms": 100}})
        Editor.ext_probe_mark = command_layer._wrap(spec, ext_probe_mark)
        command_layer.register(spec)
        try:
            server = self.server()
            data = json.loads(text_of(call(server, "cutroom_catalog", {"format": "json"})))
            self.assertNotIn("probe.mark", [command["id"] for command in data["commands"]])
            self.assertIn({"id": "probe.mark", "reason": mcp_server.EXTENSION_REASON}, data["not_offered"])
            answer = call(server, "cutroom_dry_run", {"project": str(self.project),
                                                      "plan": [{"cmd": "probe.mark", "args": {"position_ms": 100}}]})
            self.assertTrue(answer["isError"])
            self.assertIn("belongs to an extension", text_of(answer))
        finally:
            command_layer.unregister("probe.mark")
            del Editor.ext_probe_mark

    def test_plans_pass_the_content_policy(self):
        """A file the content check blocked cannot be placed by an agent's plan either (owner's addendum r3 section
        8); before item 88 the MCP server set no content gate, so a blocked file went onto the timeline."""
        talk = f"{FIXTURE_DIR}/talk.mp4"
        before = Editor.content_gate  # A window made by an earlier test may have set one; close() must restore it.
        self.policy.mkdir(parents=True)
        (self.policy / "content_policy.json").write_text(json.dumps(
            {ContentPolicy.key(talk): {"status": "blocked", "score": 0.97}}), encoding="utf-8")
        server = self.server()
        plan = [{"cmd": "clip.add", "args": {"source_id": self.refs["talk"], "track_id": "v1", "start_ms": 60000,
                                             "in_ms": 0, "duration_ms": 1000}}]
        report = json.loads(text_of(call(server, "cutroom_dry_run", {"project": str(self.project), "plan": plan})))
        self.assertFalse(report["ok"])
        self.assertIn("content policy", report["steps"][0]["error"])
        server.close()
        self.assertIs(Editor.content_gate, before, "close() puts back what the server configured")

    def test_summary_and_probe_read_and_write_nothing(self):
        server = self.server()
        before = sorted(path.name for path in self.root.iterdir())
        summary = json.loads(text_of(call(server, "cutroom_summary", {"project": str(self.project)})))
        self.assertTrue(summary["valid"])
        self.assertIn(self.refs["v1a"], summary["brief"])
        self.assertIn(self.refs["talk"], [source["id"] for source in summary["sources"]])
        self.assertEqual(summary["sequences"], [summary["sequence"]])
        sound = self.root / "tone.wav"
        with wave.open(str(sound), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(8000)
            stream.writeframes(b"\x00\x00" * 8000)
        facts = json.loads(text_of(call(server, "cutroom_probe", {"path": str(sound)})))
        self.assertEqual((facts["type"], facts["audio"], facts["video"]), ("Audio", True, False))
        self.assertAlmostEqual(facts["duration_ms"], 1000, delta=50)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()), sorted([*before, "tone.wav"]))
        self.assertFalse(self.data.exists(), "summary and probe touch no data folder")
        missing = call(server, "cutroom_summary", {"project": str(self.root / "none.cutroom")})
        self.assertTrue(missing["isError"])

    def test_the_guide_names_every_tool_option_and_hidden_command(self):
        guide = (REPO / "docs" / "MCP.md").read_text(encoding="utf-8")
        for tool in mcp_server._tools(False):
            self.assertIn(f"`{tool['name']}`", guide)
        for option in ("--read-only", "--root", "--log", "--data", "claude mcp add", ".mcp.json", "mcp_server.py"):
            self.assertIn(option, guide)
        for command_id in sorted(auto_plan.NOT_FOR_MODELS):
            self.assertIn(f"`{command_id}`", guide, f"docs/MCP.md does not say why {command_id} is not offered")
        prose = re.sub(r"```.*?```", "", guide, flags=re.S)  # A command in a code block stays on one line.
        self.assertTrue(all(len(line) <= 120 for line in prose.splitlines()))


if __name__ == "__main__":
    unittest.main()
