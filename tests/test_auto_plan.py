"""Auto Edit on commands (order of work step 9, Continue Build Instructions section 2): model providers (local and
paid, one interface; keys encrypted; consent once), plans validated and dry-run with errors sent back for
correction, placeholders, the rules fallback, applying to the open sequence as one undo step, and new tools in
trial mode. No real model or paid service is called: a scripted model, a local HTTP server and a fake SDK client
stand in for them."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import ai_providers
from ai_providers import AISettings, ProviderError, make, parse_json
import auto_plan
from auto_plan import GOALS, Plan, Step, ToolMemory, apply_plan, commands_for, dry_run, make_plan, plan_schema
import command_catalog
import command_layer
from command_fixtures import basic
from project import clone_data

command_catalog.install_commands()


class ScriptedModel:
    """Answers with the next scripted plan; keeps every prompt it was given."""
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.prompts.append((system, prompt, schema))
        return self.answers.pop(0)


def step(cmd, args, reason="because", confidence=0.7):
    return {"cmd": cmd, "args_json": json.dumps(args), "reason": reason, "confidence": confidence}


class PlanTests(unittest.TestCase):
    def test_goal_commands_and_schema_come_from_the_registry(self):
        specs = commands_for("clean_talk")
        ids = {spec.id for spec in specs}
        self.assertIn("timeline.extract_many", ids)
        self.assertTrue(all({"clean talk", "cutting"} & set(spec.goals) for spec in specs))
        self.assertFalse(ids & auto_plan.NOT_FOR_MODELS)
        schema = plan_schema(ids)
        self.assertEqual(schema["properties"]["steps"]["items"]["properties"]["cmd"]["enum"], sorted(ids))
        self.assertFalse(schema["additionalProperties"])
        for goal in GOALS:
            self.assertTrue(commands_for(goal), goal)

    def test_errors_go_back_to_the_model_and_the_corrected_plan_is_checked(self):
        editor, refs = basic()
        model = ScriptedModel(
            {"summary": "first try", "steps": [step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}),
                                                step("clip.split", {"clip_id": "no-such-clip", "position_ms": 3000})]},
            {"summary": "fixed", "steps": [step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, confidence=0.9),
                                           step("clip.split", {"clip_id": refs["v1b"], "position_ms": 14000}, confidence=0.4)]})
        plan = make_plan(model, editor.project, "clean_talk")
        self.assertEqual(plan.rounds, 1)
        self.assertEqual(plan.summary, "fixed")
        self.assertEqual([s.error for s in plan.steps], ["", ""])
        system, second_prompt, _schema = model.prompts[1]
        self.assertIn("step 2 (clip.split)", second_prompt)
        self.assertIn("Commands you may use:", model.prompts[0][1])
        # The clips are listed with their ids - short stand-ins (c1, c2...) that the answer's ids come back from.
        alias = auto_plan.Aliases(editor.project).to_alias[refs["v1a"]]
        self.assertIn(f"- {alias}: v1,", model.prompts[0][1], "The clips are listed with their ids")
        self.assertEqual([s.cmd for s in plan.steps], ["timeline.extract", "clip.split"],
                         "The steps keep the order they run in (the review shows the least certain first)")

    def test_a_step_that_stays_wrong_is_kept_out(self):
        editor, _refs = basic()
        bad = {"summary": "x", "steps": [step("clip.split", {"clip_id": "missing", "position_ms": 10})]}
        plan = make_plan(ScriptedModel(bad, bad, bad), editor.project, "clean_talk")
        self.assertEqual(plan.rounds, auto_plan.MAX_ROUNDS)
        self.assertTrue(plan.steps[0].error)
        self.assertTrue(any("will not be applied" in note for note in plan.notes))
        with self.assertRaisesRegex(ValueError, "failed its check"):
            apply_plan(editor, plan, [0])

    def test_answers_are_read_carefully(self):
        allowed = {"timeline.extract"}
        _summary, steps = auto_plan.steps_from_answer({"summary": "s", "steps": [
            {"cmd": "timeline.extract", "args_json": "{oops", "reason": "r", "confidence": 3},
            {"cmd": "media.relink", "args_json": "{}", "reason": "r", "confidence": "high"}]}, allowed, {"x"})
        self.assertIn("not JSON", steps[0].error)
        self.assertEqual(steps[0].confidence, 1.0)
        self.assertIn("not one of the commands", steps[1].error)
        self.assertEqual(steps[1].confidence, 0.5)
        self.assertTrue(steps[0].new_tool, "Not in the known set: a new tool")
        self.assertEqual(parse_json('```json\n{"a": 1}\n```'), {"a": 1})
        with self.assertRaises(ProviderError):
            parse_json("no json here")

    def test_apply_goes_into_the_open_sequence_as_one_undo_step(self):
        """The owner's decision P18 (12 November 2026): AI edits apply directly to the open sequence (the Daily
        Short, which makes a new video, is tests/test_direct_apply's)."""
        editor, refs = basic()
        original = clone_data(editor.project)
        plan = Plan("clean_talk", "s", [Step("timeline.extract", {"start_ms": 1000, "end_ms": 2000}, "r", 0.9),
                                         Step("marker.add", {"position_ms": 500, "name": "Hook"}, "r", 0.6)])
        dry_run(editor.project, plan.steps)
        depth = len(editor._undo)
        name = apply_plan(editor, plan, [0, 1])
        self.assertEqual(editor.project.sequence_name, name)
        self.assertEqual(editor.project.sequence_names, original.sequence_names, "No new sequence")
        self.assertEqual(editor.project.duration_ms, original.duration_ms - 1000)
        self.assertEqual(len(editor._undo), depth + 1, "One undo step")
        self.assertEqual(editor.history()[0][-1], "Auto Edit: Clean a talk")
        editor.undo()
        self.assertEqual(editor.project, original)

    def test_a_failing_step_changes_nothing(self):
        editor, refs = basic()
        original = clone_data(editor.project)
        plan = Plan("clean_talk", "s", [Step("marker.add", {"position_ms": 500, "name": "A"}),
                                         Step("clip.split", {"clip_id": refs["v1a"], "position_ms": 99999999})])
        with self.assertRaisesRegex(ValueError, "nothing was changed"):
            apply_plan(editor, plan, [0, 1])
        self.assertEqual(editor.project, original)
        self.assertFalse(editor.can_redo, "The undone partial plan is not one Redo away")

    def test_a_failing_step_changes_nothing_with_a_full_history_either(self):
        """The rollback counted undo steps; with the history full (HISTORY_LIMIT) the group's step replaced the
        oldest one, the depth stayed the same and the half-applied plan stayed while the error said nothing had
        changed. The revision tells; the undone step is dropped, not left on Redo."""
        from project import Editor
        editor, refs = basic()
        for index in range(Editor.HISTORY_LIMIT + 2):
            editor.add_marker(100 + index, f"m{index}")
        self.assertEqual(len(editor._undo), Editor.HISTORY_LIMIT)
        original = clone_data(editor.project)
        plan = Plan("clean_talk", "s", [Step("marker.add", {"position_ms": 500, "name": "A"}),
                                         Step("clip.split", {"clip_id": refs["v1a"], "position_ms": 99999999})])
        with self.assertRaisesRegex(ValueError, "nothing was changed"):
            apply_plan(editor, plan, [0, 1])
        self.assertEqual(editor.project, original)
        self.assertEqual(editor.project.sequence_names, original.sequence_names, "The half-made sequence is gone")
        self.assertFalse(editor.can_redo)

    def test_apply_is_refused_inside_an_open_group(self):
        """Inside an open group the plan's changes would join that group; a rollback would undo the group's own
        work. Refused before anything runs."""
        editor, _refs = basic()
        plan = Plan("clean_talk", "s", [Step("marker.add", {"position_ms": 500, "name": "A"})])
        editor.begin_group("Outer")
        try:
            editor.add_marker(1000, "Outer's own")
            with self.assertRaisesRegex(ValueError, "inside another undo group"):
                apply_plan(editor, plan, [0])
        finally:
            editor.end_group()
        self.assertEqual([m.name for m in editor.project.markers if m.name in ("Outer's own", "A")], ["Outer's own"])

    def test_the_strip_marks_cuts_where_they_join_on_the_finished_timeline(self):
        """A removed range is gone from the finished timeline: its mark is the join, the range's start minus
        everything removed before it (drawn at the planned positions, the marks drifted by the removed total)."""
        editor, _refs = basic()
        plan = Plan("clean_talk", "s", [Step("timeline.extract_many", {"ranges": [[3000, 4000], [500, 1500]]}, "r", 0.8),
                                         Step("timeline.extract", {"start_ms": 6000, "end_ms": 6500}, "r", 0.6)])
        marks = auto_plan.spans(plan, [0, 1], editor.project)
        self.assertEqual([(start, end) for start, end, _confidence, _text in marks],
                         [(250, 750), (1750, 2250), (5750, 6250)])

    def test_a_misspelt_key_inside_a_dict_argument_fails_the_dry_run(self):
        """The command keeps the keys it knows and drops the rest, so the step ran, changed nothing and was shown
        as confident. The dry run now reports it, and the command list names the keys."""
        editor, refs = basic()
        steps = [Step("audio.processing", {"clip_id": refs["v1a"], "values": {"noise_reductoin": 12}}),
                 Step("audio.processing", {"clip_id": refs["v1a"], "values": {"denoise_db": 12}})]
        dry_run(editor.project, steps)
        self.assertEqual(steps[0].error, "changed nothing: check the argument names and values")
        self.assertEqual(steps[1].error, "")
        listing = auto_plan.command_list(commands_for("polish"))
        self.assertIn("values: dict with keys highpass_hz/denoise_db/", listing)
        self.assertIn("with keys x/y/scale/rotation/opacity/", listing)

    def test_placeholders_and_the_rules_fallback(self):
        from motion_templates import default_caption
        editor, refs = basic()
        template = default_caption(editor.project)
        plan = Plan("captions", "s", [Step("captions.insert_template",
                                           {"payload": "@caption_template", "cues": [[1000, 2000, "Hello"]]})])
        dry_run(editor.project, plan.steps, {"caption_template": template})
        self.assertEqual(plan.steps[0].error, "")
        apply_plan(editor, plan, [0], placeholders={"caption_template": template})
        self.assertTrue(any(s.graphic is not None and s.graphic.text == "Hello" for s in editor.project.sources))
        fresh, refs = basic()
        rules = auto_plan.rules_plan(fresh.project, refs["v1a"], [(2000, 2600), (5000, 5010), (7000, 7900)])
        self.assertEqual(rules.steps[0].cmd, "timeline.extract_many")
        self.assertEqual(rules.steps[0].args["ranges"], [[2000, 2600], [7000, 7900]], "Tiny gaps are left alone")
        self.assertEqual(rules.steps[0].error, "")
        empty = auto_plan.rules_plan(fresh.project, refs["v1a"], [])
        self.assertIsInstance(empty, Plan)
        self.assertEqual(empty.steps, [])

    def test_the_prompt_lists_library_templates_for_graphics_goals_only(self):
        """Step 11: the planner reads every template's use_when and parameters from the library (Editor.template_store)
        for goals tagged graphics / captions / shorts / documentary, and never for a clean talk."""
        from command_fixtures import fixture_template_store
        from project import Editor
        editor, _refs = basic()
        previous = Editor.__dict__.get("template_store")
        Editor.template_store = fixture_template_store()
        try:
            for goal in ("documentary", "polish", "captions", "daily_short"):
                prompt, _notes = auto_plan.build_prompt(editor.project, goal, commands_for(goal))
                self.assertIn("Library templates", prompt, goal)
                self.assertIn('tpl-5c1e7a2b9d04 "Lower third"', prompt, goal)
                self.assertIn("steps (repeater, 1-12 items of label (text)", prompt, goal)
                self.assertIn("- template.insert(", prompt, goal)
            prompt, _notes = auto_plan.build_prompt(editor.project, "clean_talk", commands_for("clean_talk"))
            self.assertNotIn("Library templates", prompt)
            self.assertNotIn("tpl-5c1e7a2b9d04", prompt)
            Editor.template_store = None
            prompt, _notes = auto_plan.build_prompt(editor.project, "documentary", commands_for("documentary"))
            self.assertNotIn("Library templates", prompt, "No library open: nothing is listed")
            prompt, _notes = auto_plan.build_prompt(editor.project, "documentary", commands_for("documentary"),
                                                    templates=[{"id": "tpl-000000000001", "name": "Given", "use_when": "Testing.",
                                                                "aspects": ["16:9"], "duration_ms": 1000, "parameters": []}])
            self.assertIn('tpl-000000000001 "Given"', prompt)
        finally:
            Editor.template_store = previous

    def test_the_transcript_is_given_on_timeline_time(self):
        editor, refs = basic()
        talk = editor.project.clip(refs["v1b"]).source_id  # In at 20 s, on the timeline at 10 s.
        editor.set_source_transcript(talk, [[21000, 22500, "Second clip words"], [100, 900, "First clip words"]])
        text, shortened = auto_plan.timeline_transcript(editor.project)
        self.assertIn("[11.00-12.50] Second clip words", text)
        self.assertIn("[0.10-0.90] First clip words", text)
        self.assertFalse(shortened)
        _text, shortened = auto_plan.timeline_transcript(editor.project, max_chars=20)
        self.assertTrue(shortened)

    def test_new_tools_are_named_and_proposed_in_trial_mode(self):
        with tempfile.TemporaryDirectory() as folder:
            memory = ToolMemory(folder)
            self.assertEqual(memory.new_tools(), [], "The first run trusts every command it finds")
            known = memory.known()
            spec = command_layer.CommandSpec("test.new_tool", "add_marker", "New", "d", "u", (), "nothing")
            with mock.patch.dict(command_layer.REGISTRY, {"test.new_tool": spec}):
                self.assertEqual([s.id for s in memory.new_tools()], ["test.new_tool"])
                self.assertEqual(memory.new_tools(), [], "Named once")
                self.assertNotIn("test.new_tool", memory.known())
                memory.trust(["test.new_tool"])
                self.assertIn("test.new_tool", memory.known())
            self.assertTrue(known)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def _send(self, code, data):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tags":
            self._send(200, {"models": [{"name": "qwen3:4b"}, {"name": "gemma3:4b"}]})
        elif self.path == "/v1/models":
            self._send(200, {"data": [{"id": "local-model"}]})
        else:
            self._send(404, {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, dict(self.headers), body))
        plan = json.dumps({"summary": "ok", "steps": []})
        if self.path == "/api/chat":
            self._send(200, {"message": {"content": plan}})
        elif self.path == "/v1/chat/completions":
            if self.headers.get("Authorization") == "Bearer wrong":
                self._send(401, {"error": "no"})
            elif body.get("model") == "busy":
                self._send(503, {"error": "busy"})
            else:
                self._send(200, {"choices": [{"message": {"content": plan}}]})
        else:
            self._send(404, {})


class ProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _Handler)
        cls.server.requests = []
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_ollama_and_openai_compatible_servers(self):
        schema = plan_schema({"marker.add"})
        ollama = make("ollama", endpoint=self.base, model="qwen3:4b")
        self.assertEqual(ollama.models(), ["gemma3:4b", "qwen3:4b"])
        self.assertEqual(ollama.complete_json("sys", "prompt", schema)["summary"], "ok")
        path, _headers, body = self.server.requests[-1]
        # Ollama's answer is streamed with progress and a limit only on silence (OWNER_REQUESTS 84, task OLLAMA).
        self.assertEqual((path, body["format"], body["stream"]), ("/api/chat", schema, True))
        studio = make("lmstudio", endpoint=self.base + "/v1", model="local-model")
        self.assertEqual(studio.models(), ["local-model"])
        studio.complete_json("sys", "prompt", schema)
        _path, headers, body = self.server.requests[-1]
        self.assertEqual(body["response_format"]["json_schema"]["schema"], schema)
        self.assertTrue(body["response_format"]["json_schema"]["strict"])
        self.assertEqual(body["temperature"], 0)
        self.assertNotIn("Authorization", headers)
        with self.assertRaisesRegex(ProviderError, "key was not accepted"):
            make("openai_compatible", endpoint=self.base + "/v1", model="m", key="wrong").complete_json("s", "p", {})
        with self.assertRaises(ProviderError) as busy:
            make("openai_compatible", endpoint=self.base + "/v1", model="busy").complete_json("s", "p", {})
        self.assertTrue(busy.exception.retryable)
        with self.assertRaises(ProviderError) as down:
            make("ollama", endpoint="http://127.0.0.1:9", model="x").complete_json("s", "p", {})
        self.assertTrue(down.exception.retryable)
        with self.assertRaisesRegex(ProviderError, "API key"):
            make("openai", model="gpt-x").complete_json("s", "p", {})

    def test_local_servers_are_reached_past_the_system_proxy(self):
        """Reviewer's finding 4: the Windows system proxy does not bypass 127.0.0.1 on every PC, so loopback
        requests must never go through it (here a proxy setting that points at a dead port)."""
        import urllib.request
        with mock.patch.object(urllib.request, "getproxies", return_value={"http": "http://127.0.0.1:9"}), \
                mock.patch.object(urllib.request, "proxy_bypass", return_value=False), \
                mock.patch.object(urllib.request, "_opener", None):
            self.assertEqual(make("ollama", endpoint=self.base, model="qwen3:4b").models(), ["gemma3:4b", "qwen3:4b"])
            self.assertEqual(make("lmstudio", endpoint=self.base + "/v1", model="m").models(), ["local-model"])

    def test_claude_request_uses_structured_outputs_and_fallbacks(self):
        import anthropic
        calls = []
        text_block = types.SimpleNamespace(type="text", text=json.dumps({"summary": "from claude", "steps": []}))

        class Messages:
            def create(self, **params):
                calls.append(params)
                return types.SimpleNamespace(stop_reason="end_turn", content=[text_block], stop_details=None)

        fake = types.SimpleNamespace(beta=types.SimpleNamespace(messages=Messages()), messages=Messages())
        provider = make("claude", key="sk-test")
        self.assertEqual(provider.model, "claude-opus-5-5")
        schema = plan_schema({"marker.add"})
        with mock.patch.object(anthropic, "Anthropic", return_value=fake):
            answer = provider.complete_json("system text", "prompt text", schema)
        self.assertEqual(answer["summary"], "from claude")
        params = calls[-1]
        self.assertEqual(params["model"], "claude-opus-5-5")
        self.assertEqual(params["output_config"], {"effort": "high", "format": {"type": "json_schema", "schema": schema}})
        self.assertEqual((params["betas"], params["fallbacks"]), (["server-side-fallback-2026-07-01"], "default"))
        self.assertEqual(params["system"], "system text")
        self.assertNotIn("temperature", params)
        refusal = types.SimpleNamespace(stop_reason="refusal", content=[],
                                        stop_details=types.SimpleNamespace(category="cyber"))
        fake.beta.messages.create = lambda **params: refusal
        with mock.patch.object(anthropic, "Anthropic", return_value=fake):
            with self.assertRaisesRegex(ProviderError, "declined"):
                provider.complete_json("s", "p", schema)
        with self.assertRaisesRegex(ProviderError, "API key"):
            make("claude").complete_json("s", "p", schema)

    def test_settings_keys_and_consent(self):
        with tempfile.TemporaryDirectory() as folder:
            settings = AISettings(folder)
            self.assertEqual(settings.choice()["provider"], "local", "Offline first")
            settings.choose("plan", "claude", "", "")
            self.assertEqual(settings.choice()["model"], "claude-opus-5-5")
            self.assertFalse(settings.consented("claude"))
            self.assertTrue(settings.consented("ollama"), "Local providers need no consent")
            settings.record_consent("claude")
            self.assertTrue(settings.consented("claude"))
            if os.name == "nt":
                settings.set_key("claude", "sk-secret-123")
                stored = (Path(folder) / "ai" / "keys.json").read_text(encoding="utf-8")
                self.assertNotIn("sk-secret-123", stored, "Keys are stored encrypted")
                self.assertEqual(settings.key("claude"), "sk-secret-123")
                self.assertEqual(settings.provider().key, "sk-secret-123")
                settings.set_key("claude", "")
                self.assertEqual(settings.key("claude"), "")
            with self.assertRaises(ProviderError):
                settings.choose("plan", "nobody")


class SkillsAndPodcastTests(unittest.TestCase):
    """Step 15 (docs/PHASE_C_SKILLS.md): the Skills section of the prompt and the podcast goal."""

    def test_the_skills_section_sits_in_the_stable_part_before_the_rules_and_memories(self):
        editor, _refs = basic()
        skills_text = "Skills for this goal (test):\n- Tight cuts (tight-cuts): Cut the pauses."
        prompt, _notes = auto_plan.build_prompt(editor.project, "clean_talk", commands_for("clean_talk"),
                                                extra="Rules (test): keep 150 ms.", skills_text=skills_text)
        self.assertIn(skills_text, prompt)
        commands, section = prompt.index("Commands you may use:"), prompt.index(skills_text)
        self.assertLess(commands, section)
        self.assertLess(section, prompt.index("Rules (test)"), "The owner's rules and memories come after it")
        self.assertLess(section, prompt.index("Goal: Clean a talk."), "Before the goal and this project")
        plain, _notes = auto_plan.build_prompt(editor.project, "clean_talk", commands_for("clean_talk"))
        blank, _notes = auto_plan.build_prompt(editor.project, "clean_talk", commands_for("clean_talk"),
                                               skills_text="  \n")
        self.assertEqual(blank, plain, "No skills: the prompt is as before")
        model = ScriptedModel({"summary": "nothing", "steps": []})
        make_plan(model, editor.project, "clean_talk", skills_text=skills_text)
        self.assertIn(skills_text, model.prompts[0][1], "make_plan passes the skills on")

    def test_the_skills_store_feeds_the_prompt_through_for_plan(self):
        import skills
        from command_fixtures import fixture_skill_store
        editor, _refs = basic()
        selection = skills.for_plan("clean_talk", fixture_skill_store(), budget_chars=skills.LOCAL_BUDGET)
        prompt, _notes = auto_plan.build_prompt(editor.project, "clean_talk", commands_for("clean_talk"),
                                                skills_text=selection.text)
        self.assertIn("Tight cuts (fixture) (fixture-tight-cuts)", prompt)
        self.assertIn("Remove the pauses with one timeline.extract_many step.", prompt)
        self.assertNotIn("fixture-gentle-pace", prompt, "A skill that is off is not read")

    def test_the_podcast_goal_offers_angle_cuts_cuts_and_sound(self):
        self.assertEqual(GOALS["podcast"][0], "Podcast")
        self.assertIn("speaker labels", GOALS["podcast"][1])
        ids = {spec.id for spec in commands_for("podcast")}
        self.assertTrue({"multicam.cut_to_angle", "timeline.extract_many", "audio.clip", "audio.normalize_loudness",
                         "clip.enable"} <= ids, ids)
        self.assertFalse(ids & auto_plan.NOT_FOR_MODELS)
        others = {spec.id for goal in GOALS if goal != "podcast" for spec in commands_for(goal)}
        self.assertNotIn("multicam.cut_to_angle", others, "Only the podcast goal switches camera angles")
        self.assertEqual(auto_plan.group_of("multicam.cut_to_angle"), "Cuts")
        self.assertEqual(auto_plan.template_text("podcast", templates=[{"id": "tpl-000000000001"}]), "",
                         "No template library for a podcast")

    def test_a_podcast_plan_follows_the_speaker_labels_and_checks_clean(self):
        from command_fixtures import FIXTURES
        editor, refs = FIXTURES["podcast"]()
        aliases = auto_plan.Aliases(editor.project)
        wide = aliases.to_alias.get(refs["wide_track"], refs["wide_track"])
        guest_mic = aliases.to_alias.get(refs["guest_audio"], refs["guest_audio"])
        model = ScriptedModel({"summary": "Follow the speaker.", "steps": [
            step("multicam.cut_to_angle", {"track_id": "v1", "at_ms": 0}),
            step("multicam.cut_to_angle", {"track_id": "v2", "at_ms": 8000}),
            step("multicam.cut_to_angle", {"track_id": wide, "at_ms": 41000}),
            step("audio.clip", {"clip_id": guest_mic, "gain_db": 2.0})]})
        plan = make_plan(model, editor.project, "podcast")
        prompt = model.prompts[0][1]
        # Plan v2 B5: the packed transcript writes times as short seconds ("8-20", not "[8.00-20.00]").
        self.assertIn("\n8-20 Guest: Thank you.", prompt, "The speaker labels reach the model")
        self.assertIn("- multicam.cut_to_angle(", prompt)
        self.assertIn("Goal: Podcast.", prompt)
        self.assertEqual([s.error for s in plan.steps], ["", "", "", ""])
        self.assertEqual(plan.steps[2].args["track_id"], refs["wide_track"], "The stand-in id comes back real")
        name = apply_plan(editor, plan, [0, 1, 2, 3])
        self.assertEqual(editor.project.sequence_name, name)
        shown = [clip for clip in editor.project.clips
                 if editor.project.track(clip.track_id).kind == "Video" and clip.enabled
                 and clip.start_ms <= 10000 < clip.end_ms]
        self.assertEqual([clip.track_id for clip in shown], ["v2"], "The guest's camera while the guest speaks")


if __name__ == "__main__":
    unittest.main()
