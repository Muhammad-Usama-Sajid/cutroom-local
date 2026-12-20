"""Auto Edit's planning quality (plan v2 B5, section 6.4 rows 1, 10 and 14): the packed transcript with measured
delivery tags (fewer pieces for the model to read; the same plans), the owner's past choices as examples in the
prompt and the confidence calibrated after 50 decisions, and the optional beat labels on plan steps."""

import functools
import json
import os
from pathlib import Path
import random
import re
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy

import agent_runtime
import auto_plan
import delivery_tags
import speech_map
from agent_runtime import Context
from ai_learning import CALIBRATE_AFTER, Learning
from auto_plan import Plan, Step
from project import Editor, Project, Source
from rules_engine import RuleStore
from vidu_memory import MemoryStore

# ----------------------------------------------------------------------------- a ten-minute talk
TALK_WORDS = ("patience", "is", "the", "key", "to", "every", "door", "and", "the", "reward", "of", "those", "who",
              "wait", "is", "with", "Allah", "so", "remember", "that", "when", "hardship", "comes", "ease", "follows",
              "it", "our", "elders", "taught", "us", "this", "in", "every", "trial", "there", "a", "lesson", "for",
              "heart", "we", "must", "be", "grateful", "for", "what", "have", "today", "brothers", "sisters", "listen")
TALK_MS = 600_000
CHAPTER = "Chapter two begins with gratitude."


def talk_cues(seed: int = 7) -> list[list]:
    """A whisper-like transcript of ten minutes (made the same way every time): cues of 1-7 s on hundredths of a
    second, mostly closer than 0.3 s to each other, some ending a sentence, now and then a pause of 0.8-2.5 s, and
    the CHAPTER line after a 1.5 s pause near the middle."""
    rng = random.Random(seed)
    result, at = [], 0
    while at < TALK_MS - 8000:
        if at > TALK_MS // 2 and not any(cue[2] == CHAPTER for cue in result):
            at += 1500
            result.append([at, at + 2500, CHAPTER])
            at += 2500 + 120
            continue
        length = rng.choice((1200, 1600, 2400, 3200, 4000, 4800, 5600, 6800))
        text = " ".join(rng.choice(TALK_WORDS) for _ in range(max(2, round(length / 1000 * rng.uniform(2.1, 2.9)))))
        result.append([at, at + length, text[0].upper() + text[1:] + ("." if rng.random() < 0.45 else "")])
        roll = rng.random()
        at += length + (rng.choice((0, 40, 80, 120, 160, 220)) if roll < 0.72 else
                        rng.choice((350, 450, 600)) if roll < 0.9 else rng.choice((800, 1100, 1600, 2500)))
    return result


def talk_project(cues=None, *, duration_ms: int = TALK_MS):
    """(editor, clip id): a talk on V1 from 0 s with ``cues`` (the ten-minute talk by default)."""
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    source = Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", duration_ms, True, True,
                    width=1920, height=1080, fps=30.0)
    ident = editor.add_source(source)
    editor.set_source_transcript(ident, talk_cues() if cues is None else cues)
    clip = editor.add_clip(ident, "v1", start_ms=0, in_ms=0, duration_ms=duration_ms)
    return editor, clip


PIECES = re.compile(r"\d{1,3}|[^\W\d_]+|[^\w\s]")


def pieces(text: str) -> int:
    """About the pieces (tokens) a model reads: words, numbers in groups of three digits, each mark."""
    return len(PIECES.findall(text))


def fake_map(spans, duration_ms: int, speech_level: float = -20.0):
    """A speech map: voice in ``spans`` [(start, end, level dB)], the background (-60 dB) elsewhere."""
    frames = duration_ms // speech_map.FRAME_MS
    classes = numpy.full(frames, speech_map.QUIET, dtype=numpy.uint8)
    levels = numpy.full(frames, -60.0)
    for start, end, level in spans:
        classes[start // speech_map.FRAME_MS:end // speech_map.FRAME_MS] = speech_map.SPEECH
        levels[start // speech_map.FRAME_MS:end // speech_map.FRAME_MS] = level
    return speech_map.SpeechMap(levels, numpy.full(frames, 1e-6), classes, -60.0, speech_level)


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers, self.prompts, self.schemas = list(answers), [], []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.prompts.append(prompt)
        self.schemas.append(schema)
        return self.answers.pop(0)


LINE = re.compile(r"^\[?(\d+(?:\.\d+)?)-(\d+(?:\.\d+)?)\]? (.+)$")


class ReadingModel:
    """A model that reads the transcript in either form ("[12.34-15.60] words" or "12.34-15.6 words"): it splits
    the clip where the CHAPTER line starts, and cuts every pause of 0.7 s or more between two lines, keeping 150 ms
    beside the speech."""
    id, model = "reading", "test"

    def __init__(self):
        self.prompts = []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.prompts.append(prompt)
        clip = re.search(r"^- (\w+): v1,", prompt, re.M).group(1)
        lines = []
        for row in prompt.rsplit("Transcript (", 1)[1].splitlines()[1:]:
            found = LINE.match(row.strip())
            if found:
                lines.append((round(float(found.group(1)) * 1000), round(float(found.group(2)) * 1000),
                              found.group(3)))
        chapter = next(start for start, _end, text in lines if text.startswith("Chapter two"))
        ranges = [[end + 150, start - 150] for (_s, end, _t), (start, _e, _x) in zip(lines, lines[1:])
                  if start - end >= 700]
        return {"summary": "Pauses out, a cut at the chapter.", "steps": [
            {"cmd": "clip.split", "args_json": json.dumps({"clip_id": clip, "position_ms": chapter}),
             "reason": "the chapter starts", "confidence": 0.8},
            {"cmd": "timeline.extract_many", "args_json": json.dumps({"ranges": ranges}), "reason": "pauses",
             "confidence": 0.8}]}


# ----------------------------------------------------------------------------- the packed transcript
class PackedTranscriptTests(unittest.TestCase):
    def test_close_cues_join_one_line_in_short_seconds_and_pauses_and_speakers_stay_apart(self):
        editor, _clip = talk_project([[0, 1200, "Bismillah."], [1300, 2500, "Today we talk"],
                                      [2600, 4000, "about patience."], [6000, 9000, "Patience is light."],
                                      [9100, 9900, "Guest: Is it?"]], duration_ms=20000)
        text, shortened = auto_plan.packed_transcript(editor.project, maps=False)
        self.assertEqual(text.splitlines(), ["0-4 Bismillah. Today we talk about patience.",
                                             "6-9 Patience is light.", "9.1-9.9 Guest: Is it?"])
        self.assertFalse(shortened)
        self.assertEqual(auto_plan.short_seconds(754250), "754.25")
        self.assertEqual(auto_plan.short_seconds(12300), "12.3")
        old, _shortened = auto_plan.timeline_transcript(editor.project)
        self.assertIn("[0.00-1.20] Bismillah.", old, "The old form stays for the other readers of the transcript")

    def test_delivery_tags_and_long_pauses_are_measured_on_the_speech_map(self):
        cues = [[0, 4000, "a b c d e f g h i j k l"], [6000, 10000, "one two three four five six seven eight"],
                [12000, 16000, "one two three four five six seven eight"], [18000, 22000, "slow quiet last words"]]
        heard = fake_map([(0, 4000, -14.0), (6000, 10000, -20.0), (12000, 16000, -20.0), (18000, 22000, -27.0)],
                         30000)
        editor, _clip = talk_project(cues, duration_ms=30000)
        text, _shortened = auto_plan.packed_transcript(editor.project, maps=lambda _source: heard)
        self.assertEqual(text.splitlines(), [
            "0-4 a b c d e f g h i j k l {energetic}", "4-6 {long pause}",
            "6-10 one two three four five six seven eight", "10-12 {long pause}",
            "12-16 one two three four five six seven eight", "16-18 {long pause}",
            "18-22 slow quiet last words {subdued}", "22-30 {long pause}"])
        bare, _shortened = auto_plan.packed_transcript(editor.project, maps=lambda _source: None)
        self.assertNotIn("{", bare, "No map: nothing is guessed")

    def test_a_measured_pause_keeps_two_close_cues_apart(self):
        editor, _clip = talk_project([[0, 3000, "First thought"], [3200, 6000, "second thought"]], duration_ms=8000)
        heard = fake_map([(0, 3000, -20.0), (4500, 6000, -20.0)], 8000)
        text, _shortened = auto_plan.packed_transcript(editor.project, maps=lambda _source: heard)
        self.assertEqual(text.splitlines(), ["0-3 First thought", "3-4.5 {long pause}", "3.2-6 second thought",
                                             "6-8 {long pause}"],
                         "Whisper put the second cue 0.2 s after the first; the sound has 1.5 s of silence there")
        joined, _shortened = auto_plan.packed_transcript(editor.project, maps=False)
        self.assertEqual(joined.splitlines(), ["0-6 First thought second thought"])

    def test_the_ten_minute_talk_reads_in_far_fewer_pieces(self):
        editor, _clip = talk_project()
        specs = auto_plan.commands_for("clean_talk")
        old, _notes = auto_plan.build_prompt(editor.project, "clean_talk", specs, packed=False)
        new, _notes = auto_plan.build_prompt(editor.project, "clean_talk", specs, speech_maps=False)
        old_words, _short = auto_plan.timeline_transcript(editor.project)
        new_words, _short = auto_plan.packed_transcript(editor.project, maps=False)
        # Measured 13 November 2026: 151 cues -> 91 lines; transcript 2 798 -> 2 064 pieces (9 463 -> 8 295
        # characters); the request about 5 695 -> 4 974 pieces (20 281 -> 19 163 characters).
        self.assertLess(len(new_words.splitlines()), 0.65 * len(old_words.splitlines()))
        self.assertLess(len(new_words), len(old_words) * 0.9)
        self.assertLess(pieces(new_words), pieces(old_words) * 0.78)
        # The whole request is smaller by the transcript's saving (about 720 pieces). A share of the whole request
        # (it was "< 0.9 x") failed each time new commands made the command list longer (Make Chapters, 13 Nov).
        self.assertGreater(pieces(old) - pieces(new), 600, "The whole request too")
        self.assertEqual(len(old) - len(new), len(old_words) - len(new_words) + len("Transcript (timeline time):")
                         - len(auto_plan.TRANSCRIPT_HEADING), "Only the transcript changed")

    def test_plans_name_the_same_ids_and_times_from_either_transcript(self):
        editor, clip = talk_project()
        packed_model, old_model = ReadingModel(), ReadingModel()
        packed = auto_plan.make_plan(packed_model, editor.project, "clean_talk", speech_maps=lambda _source: None)
        original = auto_plan.build_prompt
        with mock.patch.object(auto_plan, "build_prompt", functools.partial(original, packed=False)):
            old = auto_plan.make_plan(old_model, editor.project, "clean_talk", speech_maps=lambda _source: None)
        self.assertIn("\n0-", packed_model.prompts[0])
        self.assertIn("\n[0.00-", old_model.prompts[0])
        self.assertEqual([(step.cmd, step.args) for step in packed.steps],
                         [(step.cmd, step.args) for step in old.steps])
        self.assertEqual(packed.steps[0].args["clip_id"], clip, "The stand-in id comes back as the real one")
        self.assertGreater(len(packed.steps[1].args["ranges"]), 10)
        self.assertEqual([step.error for step in packed.steps], ["", ""])


# ----------------------------------------------------------------------------- past choices and calibration
def record(learning: Learning, goal: str, command: str, confidence: float, total: int, kept: int, **evidence):
    steps = [Step(command, {"start_ms": 1000 * number, "end_ms": 1000 * number + 500}, f"{command} {number}",
                  confidence) for number in range(total)]
    return learning.record_plan(Plan(goal, "s", steps), list(range(kept)), **evidence)


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="cutroom-learning-")
        self.data = Path(self.temporary.name)
        self.learning = Learning(self.data)

    def tearDown(self):
        self.temporary.cleanup()

    def test_only_the_owners_own_choices_teach_what_to_leave_out(self):
        """Architecture audit (17 Nov 2026): in direct apply Cutroom's own confidence threshold chose the proposals,
        and what it left out was recorded as the owner's "unticked" - the threshold fed itself. Now a plan Cutroom
        chose (chosen_by "cutroom") never counts as left out; one the owner ticked in 4 Review still does."""
        learning = self.learning
        for _ in range(4):
            record(learning, "clean_talk", "timeline.extract", 0.2, total=3, kept=1, chosen_by="cutroom")
        self.assertEqual(learning.suggestions(), [], "Cutroom's own threshold is not the owner unticking")
        decisions = learning.decisions()
        self.assertTrue(decisions and all(decision["kept"] for decision in decisions), "only what was applied")
        for _ in range(3):
            record(learning, "clean_talk", "clip.split", 0.6, total=2, kept=0, chosen_by="owner")
        ids = [suggestion["id"] for suggestion in learning.suggestions()]
        self.assertEqual(ids, ["avoid:clean_talk:clip.split"], "the owner's own unticks still teach")

    def test_past_choices_become_a_few_short_examples_the_most_relevant_and_recent_first(self):
        learning = self.learning
        older = Plan("clean_talk", "s", [Step("timeline.extract_many", {"ranges": [[1000, 2000]]},
                                              "Remove the 12 pauses over 0.7 s", 0.8)])
        learning.record_plan(older, [0])
        plan = Plan("clean_talk", "s", [Step("clip.speed", {"clip_id": "c", "speed": 1.2},
                                             "Speed up the slow opening a little so it moves", 0.6),
                                        Step("audio.cut_fades", {"fade_ms": 10}, "Rule 'Fades': a fade", 0.9)])
        run = learning.record_plan(plan, [1])
        learning.record_followup("clean_talk", "audio.clip", run=run)
        learning.record_plan(Plan("captions", "s", [Step("captions.add", {}, "a caption", 0.7)]), [0])
        learning.record_plan(Plan("polish", "s", [Step("timeline.extract", {"start_ms": 0, "end_ms": 900},
                                                       "trim the start", 0.7)]), [0])
        offered = {spec.id for spec in auto_plan.commands_for("clean_talk")}
        lines = learning.examples("clean_talk", offered)
        self.assertEqual(lines, ["- Added by hand after a plan: audio.clip",
                                 '- Left out: clip.speed - "Speed up the slow opening a little so it moves"',
                                 '- Kept: timeline.extract_many - "Remove the 12 pauses over 0.7 s"',
                                 '- Kept: timeline.extract - "trim the start" (Polish)'],
                         "This goal's first, the most recent first; another goal's only with a command offered now")
        self.assertNotIn("audio.cut_fades", "\n".join(lines), "Cutroom's own fixes are not the owner's choices")
        self.assertFalse(any("captions.add" in line for line in lines), "Another goal's command not offered now")
        self.assertLessEqual(len(learning.examples("clean_talk", offered, limit=2)), 2)
        self.assertEqual(learning.examples("documentary"), [])
        text = learning.examples_text("clean_talk", offered)
        self.assertTrue(text.startswith("The editor's past choices"))

    def test_the_examples_reach_the_prompt_of_make_plan_and_of_the_runtime(self):
        record(self.learning, "clean_talk", "timeline.extract", 0.8, 1, 1)
        editor, _clip = talk_project([[0, 2000, "Hello there."]], duration_ms=10000)
        answer = {"summary": "none", "steps": []}
        model = ScriptedModel(answer)
        auto_plan.make_plan(model, editor.project, "clean_talk", learning=self.learning,
                            speech_maps=lambda _source: None)
        self.assertIn('- Kept: timeline.extract - "timeline.extract 0"', model.prompts[0])
        model = ScriptedModel(answer)
        ctx = Context(rules=RuleStore(self.data / "vidu").effective(goal="clean_talk", aspect="landscape"),
                      memories=[], memory_store=MemoryStore(self.data / "vidu"), placeholders={}, known=None,
                      speech_maps=lambda _source: None)
        agent_runtime.run(model, editor.project, "clean_talk", ctx)
        self.assertIn("The editor's past choices", model.prompts[0], "Found beside Vidu's memory folder")
        self.assertLess(model.prompts[0].index("The editor's past choices"), model.prompts[0].index("Goal: "))

    def test_confidence_is_calibrated_per_kind_after_50_decisions_and_not_before(self):
        learning = self.learning
        record(learning, "clean_talk", "timeline.extract", 0.9, 30, 9)    # 30 % of the sure ones kept
        record(learning, "clean_talk", "timeline.extract", 0.3, 19, 17)
        self.assertEqual(len(learning.decisions()), CALIBRATE_AFTER - 1)
        self.assertIsNone(learning.calibration())
        steps = [Step("timeline.extract", {}, "r", 0.9)]
        self.assertEqual(learning.calibrate(steps), [])
        self.assertEqual(steps[0].confidence, 0.9, "Below 50 decisions nothing changes")
        record(learning, "clean_talk", "timeline.extract", 0.3, 1, 1)     # The 50th: 18 of 20 kept
        record(learning, "clean_talk", "clip.split", 0.8, 5, 5)           # Too few of its kind
        own = Step("audio.cut_fades", {}, "Rule 'Fades'", 0.9)
        own.own_fix = True
        steps = [Step("timeline.extract", {}, "r", 0.9), Step("timeline.extract", {}, "r", 0.3),
                 Step("timeline.extract", {}, "r", 0.7), Step("clip.split", {}, "r", 0.8), own]
        changed = learning.calibrate(steps)
        self.assertEqual([step.confidence for step in steps], [0.3, 0.9, 0.54, 0.8, 0.9],
                         "The share accepted: per band, else the kind's (27 of 50), never a kind with 5")
        self.assertEqual([index for index, _before, _after in changed], [0, 1, 2])
        self.assertEqual(steps[0].model_confidence, 0.9)
        learning.record_plan(Plan("clean_talk", "s", steps[:1]), [0])
        proposal = learning.entries()[-1]["proposals"][0]
        self.assertEqual((proposal["confidence"], proposal["shown"]), (0.9, 0.3),
                         "The model's own confidence is recorded: the table never feeds on itself")

    def test_a_kept_proposal_changed_by_hand_right_after_is_not_accepted(self):
        run = record(self.learning, "clean_talk", "clip.trim", 0.8, 5, 5)  # Acting at 0, 1, 2, 3 and 4 s.
        self.learning.record_followup("clean_talk", "clip.ripple_trim", run=run, at_ms=6000)
        self.learning.record_followup("clean_talk", "audio.clip", run=run, at_ms=0)  # Another kind of change.
        decisions = self.learning.decisions()
        self.assertEqual([(item["kept"], item["corrected"], item["accepted"]) for item in decisions],
                         [(True, False, True)] * 4 + [(True, True, False)],
                         "Only the cut near the owner's own trim (within 2 s) counts as not accepted")

    def test_the_runtime_shows_the_calibrated_confidence_and_says_where_it_comes_from(self):
        record(self.learning, "clean_talk", "timeline.extract", 0.9, 50, 15)
        editor, _clip = talk_project([[0, 2000, "Hello there."], [5000, 7000, "Again."]], duration_ms=10000)
        model = ScriptedModel({"summary": "cut", "steps": [{"cmd": "timeline.extract", "args_json": json.dumps(
            {"start_ms": 2300, "end_ms": 4700}), "reason": "a pause", "confidence": 0.9}]})
        ctx = Context(rules=RuleStore(self.data / "vidu").effective(goal="clean_talk", aspect="landscape"),
                      memories=[], memory_store=MemoryStore(self.data / "vidu"), placeholders={}, known=None,
                      speech_maps=lambda _source: None)
        plan, trace = agent_runtime.run(model, editor.project, "clean_talk", ctx)
        self.assertEqual((plan.steps[0].confidence, plan.steps[0].model_confidence), (0.3, 0.9))
        self.assertIn("How sure Auto Edit is comes from your 50 past decisions: 1 proposal(s) changed.", plan.notes)
        self.assertIn("Step 1 (timeline.extract): shown 30% sure instead of the model's 90%",
                      trace.steps[-1].decisions)
        self.assertEqual(plan.steps[1].confidence, 0.9, "Cutroom's own fade step keeps its confidence")


# ----------------------------------------------------------------------------- beats
class BeatTests(unittest.TestCase):
    def test_story_goals_ask_for_a_beat_and_it_stays_optional(self):
        schema = auto_plan.plan_schema({"clip.split"}, beats=True)["properties"]["steps"]["items"]
        self.assertEqual(schema["properties"]["beat"]["enum"], ["none", "hook", "context", "payoff", "call_to_action"])
        self.assertIn("beat", schema["required"], "Strict structured outputs need every property; 'none' is free")
        self.assertNotIn("beat", auto_plan.plan_schema({"clip.split"})["properties"]["steps"]["items"]["properties"])
        answer = {"summary": "s", "steps": [
            {"cmd": "clip.split", "args_json": "{}", "reason": "r", "confidence": 0.5, "beat": beat}
            for beat in ("Hook", "call to action", "none", "climax")] + [
            {"cmd": "clip.split", "args_json": "{}", "reason": "r", "confidence": 0.5}]}
        _summary, steps = auto_plan.steps_from_answer(answer, {"clip.split"})
        self.assertEqual([step.beat for step in steps], ["hook", "call_to_action", "", "", ""])
        editor, _clip = talk_project([[0, 2000, "Hello."]], duration_ms=10000)
        short, _notes = auto_plan.build_prompt(editor.project, "daily_short", auto_plan.commands_for("daily_short"),
                                               speech_maps=False)
        talk, _notes = auto_plan.build_prompt(editor.project, "clean_talk", auto_plan.commands_for("clean_talk"),
                                              speech_maps=False)
        self.assertIn(auto_plan.BEAT_LINE, short)
        self.assertNotIn(auto_plan.BEAT_LINE, talk)

    def test_beats_are_kept_through_the_plan_the_trace_the_apply_and_the_record(self):
        editor, _clip = talk_project([[0, 2000, "Hello."], [5000, 9000, "The lesson."]], duration_ms=20000)
        answer = {"summary": "s", "steps": [
            {"cmd": "timeline.extract", "args_json": json.dumps({"start_ms": 2300, "end_ms": 4700}), "reason": "r",
             "confidence": 0.8, "beat": "hook"}]}
        with tempfile.TemporaryDirectory(prefix="cutroom-beats-") as folder:
            data = Path(folder)
            ctx = Context(rules=RuleStore(data / "vidu").effective(goal="daily_short", aspect="vertical"),
                          memories=[], memory_store=MemoryStore(data / "vidu"), placeholders={}, known=None,
                          speech_maps=lambda _source: None)
            model = ScriptedModel(answer)
            plan, trace = agent_runtime.run(model, editor.project, "daily_short", ctx)
            self.assertIn("beat", model.schemas[0]["properties"]["steps"]["items"]["properties"])
            self.assertEqual((plan.steps[0].beat, plan.steps[0].error), ("hook", ""))
            self.assertEqual(trace.steps[0].commands[0]["beat"], "hook")
            again = Plan.from_dict(json.loads(json.dumps(plan.to_dict())))
            self.assertEqual(again.steps[0].beat, "hook", "Saved with the draft")
            name = auto_plan.apply_plan(editor, again, [0])
            self.assertNotEqual(name, "")
            self.assertEqual(again.steps[0].beat, "hook")
            learning = Learning(data)
            learning.record_plan(again, [0])
            self.assertEqual(learning.entries()[-1]["proposals"][0]["beat"], "hook")
        spans = auto_plan.spans(again, [0], editor.project)
        self.assertTrue(spans[0][3].startswith("Hook: Extract range"), spans)


if __name__ == "__main__":
    unittest.main()
