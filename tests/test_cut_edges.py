"""Cut edges on the measured sound, then on the frame grid (plan v2 B5, section 6.4 row 9; cut_edges.py): a model's
cut times, written from whisper's jittery transcript, move out of the speech into the pause beside it with the
handle kept beside the speech that stays, out of a word when they fall deep inside speech, and onto the sequence's
frame grid (29.97 included); later steps are moved on the timeline the earlier ones leave; a move that would cut a
protected range is not made; the agent runtime and make_plan move them before checking, and the trace says so."""

import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy

import agent_runtime
import auto_plan
import cut_edges
import speech_map
import timecode
from agent_runtime import Context
from auto_plan import Step
from project import Editor, Project, Source
from rules_engine import RuleStore
from vidu_memory import MemoryStore


def fake_map(runs, duration_ms: int = 60000):
    """A speech map with a voice exactly in ``runs`` (source ms) and the background elsewhere."""
    frames = duration_ms // speech_map.FRAME_MS
    classes = numpy.full(frames, speech_map.QUIET, dtype=numpy.uint8)
    levels = numpy.full(frames, -60.0)
    for start, end in runs:
        classes[start // speech_map.FRAME_MS:end // speech_map.FRAME_MS] = speech_map.SPEECH
        levels[start // speech_map.FRAME_MS:end // speech_map.FRAME_MS] = -20.0
    return speech_map.SpeechMap(levels, numpy.full(frames, 1e-6), classes, -60.0, -20.0)


# The voice really stops at 3.30 s and starts again at 4.00 s; whisper wrote 3.00 and 4.20.
RUNS = [(0, 3300), (4000, 8000), (9500, 12000)]
WORDS = [[0, 600, "first"], [700, 1500, "words"], [1600, 3000, "spoken"], [4200, 4400, "and"],
         [4450, 5000, "then"], [5100, 7800, "more"], [9500, 12000, "end"]]


def talk(fps=30, words=WORDS, protected=()):
    """(editor, clip id, talk source id): a 60 s talk on V1 from 0 s with ``words``."""
    editor = Editor(Project.new("Cuts"))
    editor.set_sequence_settings(width=1920, height=1080, fps=fps)
    source = Source("src-talk", "C:/cutroom-fixture/talk.mp4", "talk.mp4", "Video", 60000, True, True,
                    width=1920, height=1080, fps=30.0)
    source.transcript_words = [list(item) for item in words]
    source.protected_ranges = [list(item) for item in protected]
    ident = editor.add_source(source)
    clip = editor.add_clip(ident, "v1", start_ms=0, in_ms=0, duration_ms=60000)
    return editor, clip, ident


def maps(runs=RUNS):
    found = fake_map(runs)
    return lambda source: found if source.id == "src-talk" else None


def on_grid(ms: int, fps) -> bool:
    return timecode.ms_of(timecode.frame_of(ms, fps), fps) == ms


def inside_word(ms: float, words=WORDS) -> bool:
    return any(start + 20 < ms < end - 20 for start, end, _text in words)


class SnapTests(unittest.TestCase):
    def test_a_removed_pause_moves_into_the_measured_pause_with_the_handle_and_onto_frames(self):
        editor, _clip, _talk = talk()
        step = Step("timeline.extract", {"start_ms": 3150, "end_ms": 4050}, "a pause", 0.8)
        moves = cut_edges.snap_steps(editor.project, [step], maps=maps())
        start, end = step.args["start_ms"], step.args["end_ms"]
        self.assertGreaterEqual(start - 3300, cut_edges.HANDLE_MS, "The kept speech before keeps its handle")
        self.assertGreaterEqual(4000 - end, cut_edges.HANDLE_MS, "and so does the speech after")
        self.assertTrue(on_grid(start, 30) and on_grid(end, 30))
        self.assertEqual((start, end), (3467, 3833), "Next frame after 3.45 s, the frame before 3.85 s")
        self.assertEqual([(move.where, move.why) for move in moves], [("start_ms", "sound"), ("end_ms", "sound")])
        self.assertEqual(cut_edges.summary(moves), ["Step 1: cut times moved - 2 to the measured sound."])

    def test_a_cut_deep_inside_speech_moves_out_of_the_word_and_never_lands_in_one(self):
        editor, clip, _talk = talk()
        split = Step("clip.split", {"clip_id": clip, "position_ms": 4700}, "a split", 0.8)  # Inside "then".
        cut_edges.snap_steps(editor.project, [split], maps=maps())
        self.assertFalse(inside_word(split.args["position_ms"]), split.args)
        self.assertTrue(4400 <= split.args["position_ms"] <= 4450, "The gap between 'and' and 'then'")
        many = Step("timeline.extract_many", {"ranges": [[1100, 2200], [4300, 5300]]}, "words", 0.8)
        cut_edges.snap_steps(editor.project, [many], maps=lambda _source: None)  # No map: the words alone.
        for start, end in many.args["ranges"]:
            self.assertFalse(inside_word(start) or inside_word(end), many.args)
            self.assertTrue(on_grid(start, 30) and on_grid(end, 30))
        self.assertEqual(many.args["ranges"], [[700, 1533], [4200, 5033]],
                         "Each edge to the nearer side of its word: 'words' and 'and' go, 'spoken' and 'more' stay")

    def test_fractional_rates_use_the_29_97_grid(self):
        editor, _clip, _talk = talk(fps="30000/1001")
        step = Step("timeline.extract_many", {"ranges": [[3150, 4050], [8200, 9300]]}, "pauses", 0.8)
        cut_edges.snap_steps(editor.project, [step], maps=maps())
        for start, end in step.args["ranges"]:
            self.assertTrue(on_grid(start, "30000/1001") and on_grid(end, "30000/1001"), step.args)
        self.assertEqual(step.args["ranges"], [[3470, 3837], [8208, 9276]],
                         "29.97 frames start at fractions of a ms: 3.470 s, not the 3.467 s of 30 fps")

    def test_later_steps_are_moved_on_the_timeline_the_earlier_ones_leave(self):
        editor, _clip, _talk = talk()
        first = Step("timeline.extract", {"start_ms": 0, "end_ms": 1000}, "cut the start", 0.8)
        # The model wrote the second step on ITS timeline: after its first cut the pause (3.3-4.0 s in the talk)
        # lies at 2.3-3.0 s. The first cut ends inside "words" (0.7-1.5 s) and moves back to 0.633 s, so the
        # pause lies at 2.667-3.367 s on the timeline the steps really leave.
        second = Step("timeline.extract", {"start_ms": 2150, "end_ms": 3050}, "a pause", 0.8)
        moves = cut_edges.snap_steps(editor.project, [first, second], maps=maps())
        self.assertEqual(first.args, {"start_ms": 0, "end_ms": 633})
        self.assertEqual((second.args["start_ms"], second.args["end_ms"]), (2833, 3200),
                         "3.467-3.833 s in the talk, as for the same pause cut on its own")
        self.assertEqual([(move.step, move.before) for move in moves if move.step == 1], [(1, 2150), (1, 3050)],
                         "Reported against the model's own times")
        editor.extract_range(0, 633)
        editor.extract_range(2833, 3200)
        talk_clips = sorted(clip.in_ms for clip in editor.project.clips)
        self.assertEqual(talk_clips, [633, 3833], "What stays: from 'words' on, and from 3.833 s in the talk")

    def test_a_move_that_would_cut_a_protected_range_is_not_made(self):
        editor, _clip, _talk = talk(protected=[(1000, 4210)])
        step = Step("timeline.extract", {"start_ms": 4300, "end_ms": 5050}, "a word", 0.8)  # Starts inside "and".
        cut_edges.snap_steps(editor.project, [step], maps=lambda _source: None)
        self.assertEqual(step.args, {"start_ms": 4300, "end_ms": 5050},
                         "Moved out of 'and' it would start inside the protected range: the model's times stay")
        free, _clip, _talk = talk()
        step = Step("timeline.extract", {"start_ms": 4300, "end_ms": 5050}, "a word", 0.8)
        cut_edges.snap_steps(free.project, [step], maps=lambda _source: None)
        self.assertNotEqual(step.args["start_ms"], 4300, "Without the protected range it moves")

    def test_source_times_of_a_ripple_trim_move_on_the_sound_and_last_whole_frames(self):
        editor, clip, _talk = talk()
        step = Step("clip.ripple_trim", {"clip_id": clip, "new_in": 4100, "new_out": 7950}, "trim", 0.8)
        cut_edges.snap_steps(editor.project, [step], maps=maps())
        self.assertLessEqual(step.args["new_in"], 4000 - cut_edges.HANDLE_MS + 1, "Before the voice starts")
        self.assertGreaterEqual(step.args["new_out"], 8000 + cut_edges.HANDLE_MS, "After the voice stops")
        self.assertTrue(on_grid(step.args["new_out"] - step.args["new_in"], 30), "It lasts whole frames")


def answer(*steps):
    return {"summary": "plan", "steps": [{"cmd": cmd, "args_json": json.dumps(args), "reason": "r",
                                          "confidence": 0.8} for cmd, args in steps]}


class ScriptedModel:
    id, model = "scripted", "test"

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600):
        self.prompts.append(prompt)
        return self.answers.pop(0)


class PlanTests(unittest.TestCase):
    def test_the_runtime_moves_the_cuts_before_its_checks_and_the_trace_says_so(self):
        editor, _clip, _talk = talk()
        with tempfile.TemporaryDirectory(prefix="cutroom-cut-edges-") as folder:
            ctx = Context(rules=RuleStore(Path(folder) / "vidu").effective(goal="clean_talk", aspect="landscape"),
                          memories=[], memory_store=MemoryStore(Path(folder) / "vidu"), placeholders={},
                          known=None, speech_maps=maps())
            model = ScriptedModel(answer(("timeline.extract", {"start_ms": 3150, "end_ms": 4050})))
            plan, trace = agent_runtime.run(model, editor.project, "clean_talk", ctx)
        self.assertEqual(plan.steps[0].args, {"start_ms": 3467, "end_ms": 3833})
        self.assertEqual(plan.steps[0].error, "")
        self.assertEqual(trace.steps[0].commands[0]["args"], {"start_ms": 3150, "end_ms": 4050},
                         "The trace keeps the model's own times")
        act = next(item for item in trace.steps if item.kind == "act")
        self.assertIn("Step 1: cut times moved - 2 to the measured sound.", act.decisions)

    def test_make_plan_moves_the_cuts_too(self):
        editor, _clip, _talk = talk()
        model = ScriptedModel(answer(("timeline.extract", {"start_ms": 3150, "end_ms": 4050})))
        plan = auto_plan.make_plan(model, editor.project, "clean_talk", speech_maps=maps())
        self.assertEqual(plan.steps[0].args, {"start_ms": 3467, "end_ms": 3833})


if __name__ == "__main__":
    unittest.main()
