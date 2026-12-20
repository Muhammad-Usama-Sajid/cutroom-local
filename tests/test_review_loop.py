"""Claude is the boss (the owner's decisions 81-83, 20 Nov 2026): Claude sees the whole video before it designs (contact
sheets), watches the finished edit and orders fixes (the review loop, up to 3 rounds), "What Vidu used" is said after
every edit, and every Claude request is measured - a lighter model for the small questions, Opus for the design and
the review. Fake providers and generated media only: nothing reaches the network."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import agent_runtime
import ai_providers
import auto_plan
import edit_design
import media_engine
import polish_recipe
import review_loop
from agent_runtime import Context, Trace
from auto_plan import Plan, Step
from edit_brief import parse_instruction
from project import Editor, Project, Source

TALK = ["Do you know how many years he was ill?", "He was ill for eighteen years.", "But he never complained.",
        "He kept his patience every single day.", "That is the lesson of patience for us."]
DESIGN = {"explain": "A calm talking-head Short with captions and one card.", "style": "talking_head_motion_short",
          "graphics": "light", "energy": "medium", "mood": "warm", "captions": True, "colour": True,
          "voice_clean": True, "transitions": False, "title": "", "motion_look": "", "animations": []}


def talk(*, card: bool = True) -> Editor:
    """A 20 s vertical talk with a transcript, and (``card``) one picture clip the edit added on V2."""
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    cues = [[n * 4000, n * 4000 + 3500, text] for n, text in enumerate(TALK)]
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 20000, True, True, 1080, 1920, 30.0,
                    transcript=cues, transcript_words=[[start, end, text.split()[0]] for start, end, text in cues])
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=20000)
    if card:
        picture = Source(uuid.uuid4().hex, "card.png", "card.png", "Image", 5000, True, False, 1080, 1920, 0.0)
        editor.add_clip(editor.add_source(picture), "v2", start_ms=4000, in_ms=0, duration_ms=3000)
    return editor


def card_id(project) -> str:
    return next(clip.id for clip in project.clips if clip.track_id == "v2")


class ScriptedClaude:
    """Claude (CLI) with scripted answers: the review answers come from ``reviews`` in order (the last repeats).
    Like the real provider it writes each request into the edit's meter, on the model ai_providers picks."""
    id, model, supports_images, last_usage = "claude_cli", "opus", True, None

    def __init__(self, reviews=(), design=None):
        self.reviews, self.design = list(reviews), design or DESIGN
        self.asked: list[tuple[str, dict, list]] = []

    def complete_json(self, system, prompt, schema, **options):
        self.asked.append((prompt, schema, list(options.get("images") or [])))
        ai_providers.record_request(self.id, ai_providers.request_model(self.id, self.model),
                                    {"input": 1000, "output": 100, "cache_read": 600, "cache_write": 0}, 2.0)
        properties = schema.get("properties", {})
        if "verdict" in properties:
            return self.reviews.pop(0) if len(self.reviews) > 1 else self.reviews[0]
        if "explain" in properties:
            return dict(self.design)
        return {}


def fix(*, tools=(), remove=(), move=()) -> dict:
    return {"verdict": "fix", "seen": "The card covers his hands.", "problems": ["The card covers his hands."],
            "tools": list(tools), "remove": list(remove), "move": list(move)}


ACCEPT = {"verdict": "accept", "seen": "Clean.", "problems": [], "tools": [], "remove": [], "move": []}


def fake_looker(calls: list, problems=("Black flashes at 3 s.",)):
    """review_loop.look without a render: the measurements, no sheets, the added clips of the project as it is."""
    def looker(project, folder, *, cancel=None, progress=None):
        calls.append(project)
        measured = review_loop.Measured(seconds=20.0, size=(1080, 1920), vertical=True, talk=True, captions=5,
                                        black_frames=[3.0] if problems else [])
        return measured, [], review_loop.added_clips(project)
    return looker


def real_validate(project, steps):
    agent_runtime.validate_steps(project, steps, Context(rules=[], placeholders={}), {"derived": False})


# ----------------------------------------------------------------------------- 1. the whole video before the design
class WholeVideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_frame_every_few_seconds_and_one_in_every_shot_on_at_most_two_sheets(self):
        times = polish_recipe.whole_video_times(20000, [(5100, 6400)])
        self.assertEqual(times[:3], [1250, 3750, 6250], "every 2.5 s")
        self.assertIn(5000, polish_recipe.whole_video_times(20000, [(3800, 6200)]), "a shot with no frame gets one")
        self.assertEqual(polish_recipe.whole_video_times(20000, [(5100, 6200)])[:3], [1250, 3750, 6250],
                         "a shot shorter than 1.2 s gets none")
        long = polish_recipe.whole_video_times(300000)
        self.assertEqual(len(long), 32, "two sheets of 16 at most")
        self.assertEqual((long[0], long[-1]), (1250, 298750), "spread over the whole video")
        with tempfile.TemporaryDirectory() as folder:
            frames = []
            for number in range(20):
                path = Path(folder) / f"f{number}.jpg"
                self.assertTrue(_jpeg(path))
                frames.append((number * 2500, path))
            sheets = polish_recipe.contact_sheets(frames, folder, upright=True)
            self.assertEqual([path.name for path in sheets], ["whole_video_1.jpg", "whole_video_2.jpg"])
            from PySide6.QtGui import QImage
            self.assertEqual(QImage(str(sheets[0])).width(), 8 * 192, "8 upright tiles a row")

    def test_the_design_sees_the_sheets_and_the_tool_manual_comes_first(self):
        class Brief:
            def text(self):
                return "A talk."
        text = edit_design.request(parse_instruction("make a short"), Brief(), tools="ALL TOOLS YOU MAY NAME ...",
                                   timeline="tracks", pictures=2, sheets=True)
        self.assertTrue(text.startswith("ALL TOOLS YOU MAY NAME"), "the same text first: the prompt cache reads it")
        self.assertIn("contact sheets of the WHOLE video (2)", text)
        self.assertNotIn("frames of this video (2, in time order)", text)

    def test_the_design_and_the_review_read_the_professional_editor_s_guide(self):
        """The owner, 4 Dec 2026: "act like a professional video editor ... learn how, when and where to use
        everything". Both the plan and the check read knowledge/pro_editor_guide.md (one line, the zoom rules, no
        echo of his words), not only the rule book's counts."""
        class Brief:
            def text(self):
                return "A talk."
        design = edit_design.request(parse_instruction("make a short"), Brief())
        review = review_loop.request("make a short", ["captions"], review_loop.Measured(seconds=20, size=(1080, 1920)),
                                     [], number=1, rounds=3, sheets=1)
        for name, text in (("design", design), ("review", review)):
            with self.subTest(name):
                self.assertIn("THE PROFESSIONAL EDITOR'S GUIDE", text)
                self.assertIn("ONE line, 1 to 3 words a card", text)
                self.assertIn("never in and out every second", text)
                self.assertIn("Never the spoken sentence", text)

    def test_a_strong_model_designs_from_the_sheets_not_four_frames(self):
        claude = ScriptedClaude()
        ctx = Context(rules=[], placeholders={}, playbook="auto", instruction=parse_instruction("make a short"),
                      frames_allowed=True)
        frames = [(at, f"frame_{at}.jpg") for at in (2500, 7500, 12500, 17500)]
        with mock.patch.object(agent_runtime, "_recipe_pictures", return_value=(frames, "")), \
                mock.patch.object(agent_runtime, "_whole_video", return_value=["whole_video_1.jpg"]) as whole:
            _plan, trace = agent_runtime.run(claude, talk(card=False).project, "polish", ctx)
        self.assertTrue(whole.called)
        design = next(item for item in claude.asked if "explain" in item[1].get("properties", {}))
        self.assertEqual(design[2], ["whole_video_1.jpg"], "one contact sheet instead of four frames")
        self.assertIn("contact sheets of the WHOLE video", design[0])
        self.assertEqual(trace.used["saw"], "1 contact sheet(s) of the whole video")

    def test_the_sheets_come_from_the_video_maps_samples(self):
        editor = talk(card=False)

        class Store:
            def __init__(self, folder):
                self.folder, self.asked = Path(folder), []

            def frames(self, path, times, height=360, cancel=None):
                self.asked.append((path, list(times), height))
                found = []
                for at in times:
                    target = self.folder / f"{at}.jpg"
                    _jpeg(target)
                    found.append(target)
                return found
        with tempfile.TemporaryDirectory() as folder:
            store = Store(folder)
            ctx = Context(rules=[], vision_store=store)
            vmap = {"shots": [{"start_ms": 0, "end_ms": 9000}, {"start_ms": 9000, "end_ms": 20000}]}
            sheets = agent_runtime._whole_video(editor.project, ctx, vmap, folder)
            self.assertEqual(len(sheets), 1)
            self.assertEqual(len(store.asked), 1, "one batch of frames for the file")
            self.assertTrue(all(at % 500 == 0 for at in store.asked[0][1]), "on the Video Map's 500 ms grid")


def _jpeg(path: Path) -> bool:
    from PySide6.QtGui import QColor, QImage
    image = QImage(202, 360, QImage.Format.Format_RGB888)
    image.fill(QColor(90, 120, 150))
    return image.save(str(path), "JPG", 80)


# ----------------------------------------------------------------------------- 2. the review loop
class ReviewRoundTests(unittest.TestCase):
    def rounds(self, claude, editor, *, validate=real_validate, rounds=review_loop.MAX_ROUNDS, problems=("x",)):
        looks, applied = [], []

        def apply(steps, number):
            plan = Plan("polish", f"round {number}", list(steps))
            auto_plan.apply_plan(editor, plan, list(range(len(steps))))
            applied.append([step.cmd for step in steps])
            return True
        with tempfile.TemporaryDirectory() as folder:
            result = review_loop.run(claude, words="make a calm short", did=["Captions, one card."],
                                     project_now=lambda: editor.project, validate=validate, apply=apply,
                                     folder=folder, rounds=rounds, looker=fake_looker(looks, problems))
        return result, looks, applied

    def test_claude_asks_for_one_fix_then_accepts(self):
        editor = talk()
        claude = ScriptedClaude([fix(move=[{"clip_id": card_id(editor.project), "start_ms": 9000,
                                            "why": "off his hands"}]), ACCEPT])
        result, looks, applied = self.rounds(claude, editor)
        self.assertEqual(result["outcome"], "accepted")
        self.assertEqual([record["verdict"] for record in result["rounds"]], ["fix", "accept"])
        self.assertEqual(applied, [["clip.move"]], "one undo step with the fix")
        self.assertEqual(editor.project.clip(card_id(editor.project)).start_ms, 9000)
        self.assertEqual(len(looks), 2, "rendered again after the fix")
        first, second = claude.asked[0][0], claude.asked[1][0]
        self.assertIn("make a calm short", first)
        self.assertIn("Problem: Black flashes at 3 s.", first, "the measured problems go to Claude")
        self.assertIn(card_id(editor.project), first, "the clips the edit added, by id")
        self.assertTrue(first.startswith("ALL TOOLS YOU MAY NAME"), "the tool manual first, as in the design")
        self.assertIn("Round 1: you said fix; Cutroom applied 1 fix(es)", second)
        lines = review_loop.round_lines(result)
        self.assertIn("Review round 1: Claude asked for fixes; Cutroom applied 1", lines[0])
        self.assertIn("Review: accepted", lines[-1])

    def test_never_more_than_three_rounds_and_the_last_fixes_are_measured(self):
        editor = talk()
        moves = [fix(move=[{"clip_id": card_id(editor.project), "start_ms": at, "why": "again"}])
                 for at in (6000, 8000, 10000, 12000)]
        result, looks, applied = self.rounds(ScriptedClaude(moves), editor)
        self.assertEqual(result["outcome"], "round limit")
        self.assertEqual(len(result["rounds"]), 3)
        self.assertEqual(len(applied), 3)
        self.assertEqual(len(looks), 4, "three rounds and one last look at the result")
        self.assertEqual(editor.project.clip(card_id(editor.project)).start_ms, 10000)

    def test_a_fix_that_only_repeats_the_spoken_words_over_the_captions_is_refused(self):
        # Proof run 4 (2 Dec 2026): the review added "Watching tutorials" / "Where clients trust" pills over the
        # captions of the same words - the owner: "a third caption comes at the very top".
        import edit_compile
        from motion_templates import default_caption
        editor = talk()
        if not edit_compile.has_captions(editor.project):
            editor.insert_caption_template(default_caption(editor.project), [(0, 2000, "watching tutorials", [])])
        pill = fix(tools=[{"cmd": "graphic.insert_motion_overlay", "why": "his words on a pill",
                           "args_json": '{"preset": "pill_label", "text": "Watching tutorials", "start_ms": 1000, '
                                        '"duration_ms": 2000, "x": 0.5, "y": 0.1}'}])
        result, _looks, applied = self.rounds(ScriptedClaude([pill, ACCEPT]), editor)
        self.assertEqual(applied, [])
        self.assertTrue(any(edit_compile.WORD_ECHO_REASON in line for line in result["rounds"][0]["refused"]),
                        result["rounds"][0]["refused"])

    def test_the_design_and_the_beat_map_never_offer_a_piece_of_spoken_words_only(self):
        import edit_compile
        import edit_design
        offered = edit_design.pieces()
        self.assertTrue(offered)
        self.assertEqual([piece for piece in offered if edit_compile.word_echo(piece)], [])
        self.assertTrue(edit_compile.word_echo("overlay.serif_keyword#key_phrase"))
        self.assertFalse(edit_compile.word_echo("moment.day_grid#days"))

    def test_the_beat_map_never_puts_his_sentence_on_a_stage(self):
        # Proof run 6 (4 Dec 2026): a quiet stretch got a full-screen grid stage of "where businesses and clients
        # trust" - chosen only for the line's key phrase, so it showed the words the captions already showed.
        import edit_compile
        for words in ("you will see the result", "clients that want video", "where businesses and clients trust"):
            with self.subTest(words):
                piece = edit_compile._beat_piece(words, 20000, [], "medium", "vertical", False)
                self.assertNotEqual(getattr(piece, "matched", None), "key_phrase", getattr(piece, "id", None))
        self.assertIsNone(edit_compile._beat_piece("you will see the result", 20000, [], "medium", "vertical", False),
                          "nothing to show there: the captions and a punch-in carry it")
        number = edit_compile._beat_piece("there are 1000 editors on Fiverr", 20000, [], "medium", "vertical", False)
        self.assertEqual(number.matched, "number", "a number he says is still pictured")

    def test_a_refused_fix_is_noted_told_to_claude_and_nothing_is_rendered_again(self):
        editor = talk()
        bad = fix(tools=[{"cmd": "graphic.insert_motion_overlay", "why": "a sweep",
                          "args_json": '{"preset": "no_such_preset", "start_ms": 1000, "duration_ms": 900}'}],
                  remove=[{"clip_id": "not-a-clip", "why": "?"}])
        claude = ScriptedClaude([bad, ACCEPT])
        result, looks, applied = self.rounds(claude, editor)
        first = result["rounds"][0]
        self.assertEqual(applied, [], "nothing passed its check")
        self.assertTrue(any("no_such_preset" in line for line in first["refused"]), first["refused"])
        self.assertTrue(any("not-a-clip" in line for line in first["refused"]))
        self.assertEqual(len(looks), 1, "nothing changed: the same preview is judged again")
        self.assertIn("refused:", claude.asked[1][0], "Claude hears what was refused")
        self.assertIn("refused 2", review_loop.round_lines(result)[0])

    def test_a_failed_answer_leaves_the_edit_as_it_is(self):
        editor = talk()
        claude = ScriptedClaude([ACCEPT])
        claude.complete_json = mock.Mock(side_effect=ai_providers.ProviderError("busy"))
        result, _looks, applied = self.rounds(claude, editor)
        self.assertEqual(applied, [])
        self.assertTrue(result["outcome"].startswith("no answer: busy"))

    def test_the_measured_problems_in_plain_words(self):
        measured = review_loop.Measured(seconds=30, size=(720, 1280), vertical=True, talk=True, captions=0,
                                        soft_picture=[[19.5, 25.5]], lufs=-19.0, peak=-0.2, pauses=[[4.0, 6.1]])
        text = " ".join(measured.problems())
        for words in ("blurred at 19.5-25.5 s", "-19 LUFS", "peaks at -0.2 dB", "1 pause(s)", "no captions",
                      "not 1080 x 1920"):
            self.assertIn(words, text)
        self.assertEqual(review_loop.Measured(size=(1080, 1920), vertical=True, talk=True, captions=3,
                                              lufs=-14.2, peak=-1.5).problems(), [])


class LookTests(unittest.TestCase):
    """The real preview: rendered from the timeline, measured and laid out on contact sheets (generated media)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = tempfile.TemporaryDirectory(prefix="cutroom-review-")
        cls.video = Path(cls.folder.name) / "talk.mp4"
        ffmpeg, _probe = media_engine.discover_tools()
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=4", "-f",
                        "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4", "-map", "0:v", "-map",
                        "1:a", "-af", "volume=enable='between(t,1.2,2.8)':volume=0", "-c:v", "libx264", "-preset",
                        "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.video)],
                       check=True, capture_output=True, timeout=120)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_the_pause_left_in_the_sound_is_found(self):
        found = review_loop.pauses(self.video)
        self.assertEqual(len(found), 1, found)
        self.assertAlmostEqual(found[0][0], 1.2, delta=0.15)
        self.assertAlmostEqual(found[0][1], 2.8, delta=0.15)

    def test_a_preview_of_the_real_timeline_is_measured_and_sheeted(self):
        editor = Editor(Project.new("Look"))
        editor.set_sequence_settings(width=360, height=640, fps=30)
        source = media_engine.probe_media(self.video)
        source.transcript = [[0, 1100, "Hello"], [2900, 4000, "again"]]
        editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=4000)
        with tempfile.TemporaryDirectory() as folder:
            measured, sheets, clips = review_loop.look(editor.project, Path(folder))
            self.assertTrue((Path(folder) / "preview.mp4").is_file())
            self.assertEqual(len(sheets), 1)
            self.assertTrue(Path(sheets[0]).is_file())
        self.assertEqual(clips, [], "the talk itself is never offered for removal")
        self.assertEqual(measured.black_frames, [])
        self.assertTrue(measured.pauses, "the 1.6 s of silence")
        self.assertIsNotNone(measured.lufs)
        problems = " ".join(measured.problems())
        self.assertIn("pause(s)", problems)
        self.assertIn("no captions", problems)
        self.assertIn("not 1080 x 1920", problems)


# ----------------------------------------------------------------------------- 3-4. usage and What Vidu used
class UsageTests(unittest.TestCase):
    def test_small_questions_go_to_the_lighter_model_the_design_and_review_to_opus(self):
        claude = ScriptedClaude()
        ctx = Context(rules=[], placeholders={}, playbook="auto", instruction=parse_instruction("make a short"))
        _plan, trace = agent_runtime.run(claude, talk(card=False).project, "polish", ctx)
        by_purpose = {record["purpose"]: record["model"] for record in trace.usage}
        self.assertEqual(by_purpose["the edit design"], "opus")
        self.assertEqual(by_purpose["the story outline and the closed choices"], "sonnet")
        total = ai_providers.usage_totals(trace.usage)
        self.assertEqual(total["requests"], len(claude.asked), "every request measured")
        self.assertEqual(total["input"], 1000 * len(claude.asked), "the tokens summed")
        self.assertEqual(total["cache_read"], 600 * len(claude.asked))
        self.assertGreaterEqual(trace.tokens, total["input"] + total["output"])
        with ai_providers.purpose("repairs", light=True):
            self.assertEqual(ai_providers.request_model("claude_cli", "opus"), "sonnet")
            self.assertEqual(ai_providers.request_model("claude_cli", "sonnet"), "sonnet", "his lighter choice")
            self.assertEqual(ai_providers.request_model("ollama", "qwen3.5:4b"), "qwen3.5:4b")
        self.assertEqual(ai_providers.request_model("claude_cli", "opus"), "opus", "outside: the chosen model")

    def test_the_cli_runs_a_small_question_on_sonnet_and_records_the_cached_tokens(self):
        import claude_cli
        import proc_guard

        class Process:
            def __init__(self, command, **_kwargs):
                self.args, self.returncode = command, 0

            def communicate(self, data=None, timeout=None):
                usage = {"input_tokens": 50, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 10,
                         "output_tokens": 30}
                return json.dumps({"type": "result", "subtype": "success", "is_error": False,
                                   "result": '{"ok": true}', "usage": usage}).encode("utf-8"), b""
        started = []
        signed_in = subprocess.CompletedProcess([], 0, json.dumps({"loggedIn": True,
                                                                   "authMethod": "claude.ai"}).encode(), b"")
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "claude.exe"
            exe.write_bytes(b"")
            provider = claude_cli.ClaudeCliProvider(endpoint=str(exe), model="opus")
            schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}
            meter = ai_providers.UsageMeter()
            with mock.patch.object(proc_guard, "popen", side_effect=lambda command, **kw: started.append(
                    Process(command)) or started[-1]), \
                    mock.patch.object(proc_guard, "run", return_value=signed_in), \
                    mock.patch.object(claude_cli, "_SIGNED_IN", set()), ai_providers.metering(meter):
                with ai_providers.purpose("reading your words", light=True):
                    provider.complete_json("S", "Read his words.", schema)
                with ai_providers.purpose("the edit design"):
                    provider.complete_json("S", "Design it.", schema, images=[])
        models = [process.args[process.args.index("--model") + 1] for process in started]
        self.assertEqual(models, ["sonnet", "opus"])
        self.assertEqual([(record["purpose"], record["model"], record["input"], record["cache_read"],
                           record["output"]) for record in meter.records],
                         [("reading your words", "sonnet", 960, 900, 30), ("the edit design", "opus", 960, 900, 30)])
        lines = review_loop.usage_lines(meter.records)
        self.assertIn("AI requests: 2 - 1,920 tokens read (1,800 of them from the cache), 60 written", lines[0])
        self.assertTrue(any(line.startswith("- sonnet: 1 request(s)") and "reading your words" in line
                            for line in lines))

    def test_what_vidu_used_lists_models_steps_review_and_tokens(self):
        editor = talk()
        steps = [Step("captions.insert_template", {"payload": {}, "cues": []}, "captions", 0.8),
                 Step("engine.render_layer", {"engine": "remotion", "composition": "b1v03/DayGrid"}, "days", 0.8),
                 Step("graphic.add", {"text": "x"}, "a title", 0.8, error="it would cover his face")]
        plan = Plan("polish", "A calm Short.", steps)
        trace = Trace("run-1", "polish")
        trace.used = {"model": "claude_cli opus", "saw": "2 contact sheet(s) of the whole video",
                      "caption_style": "", "person_mask": True,
                      "broll": [{"query": "stack of coins", "credit": "Photo by A on Pexels", "licence": "Pexels"}]}
        trace.review = [{"rounds": [{"round": 1, "verdict": "fix", "applied": ["moved c1 to 0:09.0"],
                                     "refused": [], "problems": []},
                                    {"round": 2, "verdict": "accept", "applied": [], "refused": [],
                                     "problems": []}], "outcome": "accepted", "final_problems": []}]
        trace.usage = [{"purpose": "the edit design", "model": "opus", "input": 30000, "output": 2000,
                        "cache_read": 0, "seconds": 80},
                       {"purpose": "the review of the finished edit", "model": "opus", "input": 28000,
                        "output": 500, "cache_read": 20000, "seconds": 40},
                       {"purpose": "the story outline and the closed choices", "model": "sonnet", "input": 9000,
                        "output": 800, "cache_read": 0, "seconds": 20}]
        lines = review_loop.used_lines(plan, [0, 1], trace, editor.project)
        text = "\n".join(lines)
        for words in ("The AI that designed the edit: claude_cli opus (it saw 2 contact sheet(s) of the whole video)",
                      "MediaPipe", "1 Remotion piece(s) (b1v03/DayGrid)", "Caption style: Cutroom's own",
                      "B-roll \"stack of coins\": Photo by A on Pexels (Pexels)", "Steps: 2 applied, 1 left out",
                      "Not done: a title - it would cover his face", "Review round 1: Claude asked for fixes",
                      "Review: accepted", "AI requests: 3 - 67,000 tokens read (20,000 of them from the cache)",
                      "- sonnet: 1 request(s)", "- opus: 2 request(s)"):
            self.assertIn(words, text)


# ----------------------------------------------------------------------------- the chat and the overnight queue
class ChatReviewTests(unittest.TestCase):
    """The chat's applied edit is reviewed in the real window: the fix goes in as one undo step after a recovery
    checkpoint, then the chat says Done and "What Vidu used"; the overnight queue waits for it."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_chat_edit_is_reviewed_fixed_once_and_the_list_is_said(self):
        import shutil
        import main_window
        folder = tempfile.mkdtemp(prefix="cutroom-chat-review-")
        self.addCleanup(shutil.rmtree, folder, True)  # Runs last: after the window closed its log.
        window = main_window.MainWindow(data_dir=Path(folder) / "data", offer_recovery=False)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        built = talk()
        for source in built.project.sources:
            window.editor.add_source(source)
        for clip in built.project.clips:
            window.editor.add_clip(clip.source_id, clip.track_id, start_ms=clip.start_ms, in_ms=clip.in_ms,
                                   duration_ms=clip.duration_ms)
        card = card_id(window.editor.project)
        controller = window.vidu
        window.vidu.show_chat()
        chat = controller.chat
        claude = ScriptedClaude([fix(move=[{"clip_id": card, "start_ms": 9000, "why": "off his hands"}]),
                                 ACCEPT])
        auto = window.auto_edit
        plan = Plan("polish", "A calm Short: captions, one card.", [Step("graphic.add", {}, "x", 0.8)],
                    notes=["Style: calm."])
        auto.draft = {"goal": "polish", "plan": plan, "trace": None, "provider": claude, "placeholders": {}}
        trace = Trace("run-chat", "polish", provider="claude_cli", model="opus")
        trace.used = {"model": "claude_cli opus", "saw": "1 contact sheet(s) of the whole video", "pictures": 4}
        chat.busy = True
        controller.chat_watch.begin()
        looks = []
        undo_before = list(window.editor._undo_labels)
        project_id = window.editor.project.id
        with mock.patch.object(review_loop, "look", side_effect=fake_looker(looks)):
            controller.record_applied(trace, [0])
            self.assertTrue(controller.reviewing(), "the chat's edit counts as working while Claude watches")
            end = time.monotonic() + 60
            while controller.reviewing() and time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.01)
        self.assertFalse(controller.reviewing())
        self.assertEqual(window.editor.project.clip(card).start_ms, 9000, "Claude's fix is on the timeline")
        labels = window.editor._undo_labels
        self.assertEqual(len(labels), len(undo_before) + 1, "one undo step")
        self.assertIn("Auto Edit", labels[-1])
        self.assertEqual(len(auto.checkpoints.list(project_id)), 1, "a recovery checkpoint before the fix")
        self.assertEqual(len(looks), 2)
        texts = [message["text"] for message in chat.messages]
        done = next(index for index, text in enumerate(texts) if text.startswith("Done."))
        used = next(index for index, text in enumerate(texts) if text.startswith("What Vidu used:"))
        self.assertLess(done, used, "Done first, then What Vidu used")
        self.assertIn("Review: accepted", texts[used])
        self.assertIn("AI requests: 2", texts[used], "the review's requests counted")
        self.assertEqual(trace.review[-1]["outcome"], "accepted")
        self.assertEqual(controller.last_used[0], "What Vidu used:")

    def test_the_overnight_queue_waits_for_the_review_and_reports_it(self):
        import vidu_overnight
        window = mock.Mock()
        window.vidu.chat.busy = False
        window.auto_edit.job = window.auto_edit._complete_job = None
        window.job = None
        window.vidu.reviewing = lambda: True
        runner = vidu_overnight.Runner.__new__(vidu_overnight.Runner)
        runner.window = window
        self.assertFalse(runner._idle(), "Claude still watching: no export yet")
        window.vidu.reviewing = lambda: False
        self.assertTrue(runner._idle())
        with tempfile.TemporaryDirectory() as folder:
            store = vidu_overnight.QueueStore(folder)
            store.set_queue([("talk.mp4", "a calm short")], Path(folder) / "out")
            store.update(store.items[0]["id"], status=vidu_overnight.DONE, review="accepted (2 rounds)",
                         used=["What Vidu used:", "- AI requests: 4 - 90,000 tokens read"])
            runner.store = store
            runner._write_report()
            report = (Path(folder) / "out" / "REPORT.md").read_text(encoding="utf-8")
        self.assertIn("| Result | Review |", report)
        self.assertIn("| edited | accepted (2 rounds) |", report)
        self.assertIn("- AI requests: 4 - 90,000 tokens read", report)


if __name__ == "__main__":
    unittest.main()
