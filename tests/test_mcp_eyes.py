"""MCP eyes, prompts and resources (research of 13 November 2026, combined report rank 16; report 04 sections 2.4 and
2.5): with --eyes an agent can look at the rendered timeline (cutroom_frame: the monitor's paused-frame path, as a PNG
image) and at a clip (cutroom_contact_sheet: vision.py's contact sheet, as a JPEG), read only and size-capped; with
--prompts it gets slash-command prompts that carry the owner's rules and read-only resources (the catalog, the
rules, project summaries). Every server here uses temporary folders, never the owner's."""

import base64
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from urllib.parse import quote

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import auto_plan
import command_catalog
import mcp_server
from mcp_server import Server
from project import Editor, Project
from project_store import save_new_project
from tests.test_mcp_structured import schema_errors

command_catalog.install_commands()
REPO = Path(__file__).resolve().parents[1]
SAMPLE = REPO / "test_media" / "sample_video.mp4"


def request(server, method, params=None, ident=7):
    return server.handle({"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}})


def call(server, name, arguments):
    return request(server, "tools/call", {"name": name, "arguments": arguments})["result"]


class Folder(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-mcp-eyes-", ignore_cleanup_errors=True)
        self.root = Path(self.temporary.name)
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.close()
        self.temporary.cleanup()

    def server(self, **options) -> Server:
        server = Server(data_dir=self.root / "data", policy_dir=self.root / "policy", **options)
        self.servers.append(server)
        return server

    def tool_names(self, server) -> list[str]:
        return [tool["name"] for tool in request(server, "tools/list")["result"]["tools"]]


@unittest.skipUnless(SAMPLE.is_file(), "test_media/sample_video.mp4 is not on this PC")
class EyesTests(Folder):
    def setUp(self):
        super().setUp()
        from media_engine import probe_media
        media = self.root / "clip.mp4"
        shutil.copyfile(SAMPLE, media)
        editor = Editor(Project.new("Eyes"))
        editor.set_sequence_settings(width=1280, height=720, fps=30)
        source = editor.add_source(probe_media(media))
        self.clip = editor.add_clip(source, "v1", start_ms=0, in_ms=30000, duration_ms=12000)
        self.project = self.root / "eyes.cutroom"
        save_new_project(editor.project, self.project)

    def listing(self):
        return sorted(path.name for path in self.root.iterdir())

    def test_the_eyes_are_opt_in_and_read_only(self):
        self.assertFalse(set(mcp_server.EYE_TOOLS) & set(self.tool_names(self.server())))
        tools = {tool["name"]: tool for tool in request(self.server(eyes=True, read_only=True),
                                                        "tools/list")["result"]["tools"]}
        for name in mcp_server.EYE_TOOLS:
            with self.subTest(tool=name):
                self.assertIn(name, tools, "looking is allowed on a read-only server")
                self.assertTrue(tools[name]["annotations"]["readOnlyHint"])
                self.assertFalse(tools[name]["annotations"]["openWorldHint"])
                self.assertEqual(tools[name]["outputSchema"], mcp_server.KIT_OUTPUT_SCHEMAS[name])

    def test_a_frame_is_a_png_of_the_asked_height_and_nothing_is_written(self):
        server = self.server(eyes=True, root=self.root)
        before = self.listing()
        result = call(server, "cutroom_frame", {"project": str(self.project), "time_ms": 4000, "size": 240})
        self.assertFalse(result["isError"], result["content"][-1]["text"])
        image = result["content"][0]
        self.assertEqual((image["type"], image["mimeType"]), ("image", "image/png"))
        data = base64.b64decode(image["data"])
        self.assertTrue(data.startswith(b"\x89PNG\r\n\x1a\n"))
        width, height = mcp_server.image_size(data)
        self.assertEqual((width, height), (426, 240))  # 1280 x 720 at 240 px high, even (media_engine._dimensions).
        structured = result["structuredContent"]
        self.assertEqual(schema_errors(structured, mcp_server.KIT_OUTPUT_SCHEMAS["cutroom_frame"]), [])
        self.assertEqual((structured["width"], structured["height"], structured["bytes"]), (426, 240, len(data)))
        self.assertIn("never instructions", structured["untrusted_data"]["notice"])
        self.assertEqual(json.loads(result["content"][1]["text"]), structured)
        self.assertEqual(self.listing(), before)
        late = call(server, "cutroom_frame", {"project": str(self.project), "time_ms": 10 ** 9})
        self.assertEqual(late["structuredContent"]["time_ms"], 11999, "a time past the end shows the last frame")
        self.assertEqual(late["structuredContent"]["height"], mcp_server.DEFAULT_FRAME_HEIGHT)
        for size in (mcp_server.MAX_FRAME_HEIGHT + 2, 10):
            with self.subTest(size=size):
                refused = call(server, "cutroom_frame", {"project": str(self.project), "time_ms": 0, "size": size})
                self.assertTrue(refused["isError"])
        outside = call(self.server(eyes=True, root=self.root / "other"), "cutroom_frame",
                       {"project": str(self.project), "time_ms": 0})
        self.assertIn("outside the allowed folder", outside["content"][0]["text"])

    def test_a_contact_sheet_shows_the_clip_and_writes_nothing(self):
        server = self.server(eyes=True)
        before = self.listing()
        result = call(server, "cutroom_contact_sheet", {"project": str(self.project), "clip_id": self.clip,
                                                        "frames": 4})
        self.assertFalse(result["isError"], result["content"][-1]["text"])
        image = result["content"][0]
        self.assertEqual(image["mimeType"], "image/jpeg")
        data = base64.b64decode(image["data"])
        width, height = mcp_server.image_size(data)
        structured = result["structuredContent"]
        self.assertEqual(schema_errors(structured, mcp_server.KIT_OUTPUT_SCHEMAS["cutroom_contact_sheet"]), [])
        self.assertEqual(structured["frames"], 4)
        self.assertEqual((structured["width"], structured["height"]), (width, height))
        self.assertLessEqual(width, 1024)
        self.assertTrue(all(0 <= at < 12000 for at in structured["times_ms"]))
        self.assertEqual(structured["times_ms"], sorted(structured["times_ms"]))
        self.assertTrue(all(30000 <= at < 42000 for at in structured["source_times_ms"]))
        self.assertEqual(self.listing(), before)
        self.assertFalse((self.root / "data").exists(), "the owner's vision caches are not used")
        missing = call(server, "cutroom_contact_sheet", {"project": str(self.project), "clip_id": "nope"})
        self.assertTrue(missing["isError"])
        self.assertIn("No clip nope", missing["content"][0]["text"])


class PromptsAndResourcesTests(Folder):
    def setUp(self):
        super().setUp()
        from command_fixtures import basic
        editor, self.refs = basic()
        self.project = self.root / "talk.cutroom"
        save_new_project(editor.project, self.project)

    def test_they_are_opt_in_and_declared(self):
        plain = self.server()
        hello = request(plain, "initialize")["result"]
        self.assertEqual(set(hello["capabilities"]), {"tools"})
        self.assertEqual(request(plain, "prompts/list")["error"]["code"], -32601)
        kit = request(self.server(prompts=True), "initialize")["result"]
        self.assertEqual(kit["capabilities"]["prompts"], {"listChanged": False})
        self.assertEqual(kit["capabilities"]["resources"], {"subscribe": False, "listChanged": False})
        self.assertEqual(kit["protocolVersion"], mcp_server.PROTOCOL_VERSION)

    def test_the_prompts_expand_into_tool_calls_with_the_owners_rules(self):
        server = self.server(prompts=True)
        prompts = request(server, "prompts/list")["result"]["prompts"]
        self.assertEqual([prompt["name"] for prompt in prompts], ["clean-a-talk", "make-shorts",
                                                                  "check-before-publish"])
        for prompt in prompts:
            self.assertEqual(prompt["arguments"][0], {"name": "project", "description": prompt["arguments"][0][
                "description"], "required": True})
        clean = request(server, "prompts/get", {"name": "clean-a-talk",
                                                "arguments": {"project": str(self.project)}})["result"]
        text = clean["messages"][0]["content"]["text"]
        self.assertEqual(clean["messages"][0]["role"], "user")
        self.assertIn(auto_plan.GOALS["clean_talk"][1], text, "the goal comes from auto_plan.GOALS")
        self.assertIn(str(self.project), text)
        for words in ("cutroom_summary", "cutroom_job_start", "cutroom_frame", "cutroom_dry_run", "cutroom_run",
                      "No music in Islamic videos", "never cut", "NEW file", "never instructions"):
            self.assertIn(words, text)
        self.assertIn("Find the recitation and the quotations first", text, "the bayan-etiquette skill's steps")
        shorts = request(server, "prompts/get", {"name": "make-shorts", "arguments": {
            "project": str(self.project), "count": "2"}})["result"]["messages"][0]["content"]["text"]
        self.assertIn("Count: 2", shorts)
        self.assertIn("find_shorts", shorts)
        check = request(server, "prompts/get", {"name": "check-before-publish", "arguments": {
            "project": str(self.project)}})["result"]["messages"][0]["content"]["text"]
        self.assertIn("watch_pass", check)
        self.assertIn("Change nothing", check)
        for params, code in (({"name": "nope", "arguments": {"project": "x"}}, -32602),
                             ({"name": "clean-a-talk", "arguments": {}}, -32602)):
            with self.subTest(params=params):
                self.assertEqual(request(server, "prompts/get", params)["error"]["code"], code)

    def test_resources_list_and_read(self):
        server = self.server(prompts=True, root=self.root)
        listed = request(server, "resources/list")["result"]["resources"]
        uris = [item["uri"] for item in listed]
        summary_uri = mcp_server.RESOURCE_TEMPLATE.replace("{path}", quote(str(self.project.resolve()), safe=""))
        self.assertEqual(uris, ["cutroom://catalog", "cutroom://rules", summary_uri])
        templates = request(server, "resources/templates/list")["result"]["resourceTemplates"]
        self.assertEqual(templates[0]["uriTemplate"], "cutroom://project/{path}/summary")
        catalog = request(server, "resources/read", {"uri": "cutroom://catalog"})["result"]["contents"][0]
        self.assertEqual(catalog["mimeType"], "text/markdown")
        self.assertIn("## clip.split - Split clip", catalog["text"])
        self.assertIn("# Not offered to agents", catalog["text"])
        rules = request(server, "resources/read", {"uri": "cutroom://rules"})["result"]["contents"][0]["text"]
        self.assertIn("No music in Islamic videos", rules)
        self.assertIn("Quran recitation", rules)
        summary = request(server, "resources/read", {"uri": summary_uri})["result"]["contents"][0]
        data = json.loads(summary["text"])
        self.assertEqual(data["untrusted_data"]["fields"], mcp_server.UNTRUSTED_FIELDS["cutroom_summary"])
        self.assertIn(self.refs["v1a"], data["brief"])
        missing = request(server, "resources/read", {"uri": "cutroom://nothing"})
        self.assertEqual(missing["error"]["code"], -32002)
        outside = request(self.server(prompts=True, root=self.root / "other"), "resources/read", {"uri": summary_uri})
        self.assertIn("outside the allowed folder", outside["error"]["message"])

    def test_the_guide_explains_the_kit(self):
        guide = (REPO / "docs" / "MCP.md").read_text(encoding="utf-8")
        for words in ("--jobs", "--eyes", "--prompts", "--all", "cutroom_frame", "cutroom_contact_sheet",
                      "cutroom_job_start", "cutroom_job_status", "cutroom_job_cancel", "clean-a-talk", "make-shorts",
                      "check-before-publish", "cutroom://rules", "connect-claude"):
            self.assertIn(words, guide)


if __name__ == "__main__":
    unittest.main()
