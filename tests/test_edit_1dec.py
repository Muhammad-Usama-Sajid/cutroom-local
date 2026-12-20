"""The owner's own edit of 1 Dec 2026 (journal fd5c36ce84b9: a 29 s classroom video, 1920 x 1080 at 59.94 frames a
second, "add a bg nasheed add a captions and voice over and I want Animated Motion Graphics"): after 21 minutes the
video had no captions and no story animation. The faults it showed, each checked against the old behaviour.

1. A phone's frame rate is an exact ratio ("60000/1001"). float() of that text failed, so the story animation "could
   not be made (could not convert string to float)" and every new animation was left out.
2. Every caption was refused. A line moved off a face went to the very bottom of the wide frame, inside the 5 % safe
   margin, and the rule 'Text keeps the safe margins' then refused the whole captions step. Cutroom's fix for it went
   into the payload, which a line's own place overrides, so it changed nothing.

Generated projects and fake providers only: nothing reaches the network."""

import os
from types import SimpleNamespace
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime
from agent_runtime import Context
from auto_plan import Step
import command_catalog
import command_layer
import edit_compile
from project import Editor, Project, Source
import rules_engine
import story_maker

PHONE_RATE = "60000/1001"


def setUpModule():
    command_catalog.install_commands()


def rule(check: str):
    starter = next(item for item in rules_engine.STARTER if item["action"].get("check") == check)
    return rules_engine.Rule.from_dict(starter)


def wide_talk(duration_ms: int = 20000) -> Editor:
    """His video's shape: 1920 x 1080 at 59.94 frames a second."""
    editor = Editor(Project.new("Class"))
    editor.set_sequence_settings(width=1920, height=1080, fps=PHONE_RATE)
    source = Source(uuid.uuid4().hex, "class.mov", "class.mov", "Video", 60000, True, True, 1920, 1080, 59.94)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration_ms)
    return editor


def margin_findings(project) -> list:
    return list(rules_engine.findings(project, [rule("safe_margins")], {}, cheap_only=True))


# ----------------------------------------------------------------------------- 1. a phone's frame rate
class PhoneFrameRateTests(unittest.TestCase):
    def test_a_ratio_rate_is_read_as_frames_a_second(self):
        self.assertAlmostEqual(agent_runtime.frames_a_second(wide_talk().project), 59.94, places=2)
        self.assertEqual(agent_runtime.frames_a_second(SimpleNamespace(fps=30)), 30.0)  # No valid rate: 30.

    def test_the_story_is_asked_for_with_the_rate_as_a_number(self):
        result = wide_talk().project
        design = SimpleNamespace(story={"style": "06-warm-canvas", "beats": []})
        made = {}
        with mock.patch.object(agent_runtime, "_story_card", return_value=SimpleNamespace(id="warm")), \
                mock.patch.object(story_maker, "timeline_words", return_value=[]), \
                mock.patch.object(story_maker, "render_footage", return_value="footage.mp4"), \
                mock.patch("broll.protected_spans", return_value=[]), \
                mock.patch.object(agent_runtime, "_story_folder", return_value=mock.MagicMock()), \
                mock.patch("story_render.missing", return_value=""), \
                mock.patch.object(story_maker, "make_story", side_effect=lambda *a, **k: made.update(k)):
            agent_runtime.make_story(object(), result, design, SimpleNamespace(cold_open=None, removed=[]), None,
                                     SimpleNamespace(text=""), {}, islamic=False)
        self.assertIsInstance(made["fps"], float)
        self.assertAlmostEqual(made["fps"], 59.94, places=2)

    def test_no_claude_request_for_a_story_that_cannot_be_drawn(self):
        # The proof run of 1 Dec: 15 minutes of Opus wrote a story page, then "The HyperFrames install ... was not
        # found". The check now comes before the request and before the footage render.
        import story_render
        design = SimpleNamespace(story={"style": "06-warm-canvas", "beats": []})
        with mock.patch.object(agent_runtime, "_story_card", return_value=SimpleNamespace(id="warm")), \
                mock.patch("story_render.missing", return_value=story_render.NO_PUPPETEER), \
                mock.patch.object(story_maker, "render_footage") as footage, \
                mock.patch.object(story_maker, "make_story") as asked:
            with self.assertRaises(story_maker.StoryError) as caught:
                agent_runtime.make_story(object(), wide_talk().project, design,
                                         SimpleNamespace(cold_open=None, removed=[]), None, SimpleNamespace(text=""),
                                         {}, islamic=False)
        self.assertIn("HyperFrames", str(caught.exception))
        asked.assert_not_called()
        footage.assert_not_called()

    def test_a_vertical_frame_keeps_a_phones_ratio_rate(self):
        # Proof run 2 (2 Dec 2026): IMG_0012 at 59.94 fps got NO plan - "sequence.settings: 'fps' must be a whole
        # number" - when the compiler made the 1080x1920 frame with the project's own rate "60000/1001".
        import command_catalog
        import command_layer
        from project import Editor
        command_catalog.install_commands()
        editor = Editor(wide_talk().project)
        for command in ("sequence.settings", "sequence.add"):
            spec = command_layer.get(command)
            args = {"width": 1080, "height": 1920, "fps": "60000/1001", **({"name": "Tall"} if command == "sequence.add"
                                                                          else {})}
            getattr(editor, spec.method)(**command_layer.validate(spec, args))
            self.assertEqual(editor.project.fps, "60000/1001", command)
        for wrong in ("59.94", True, 0, "abc"):
            with self.assertRaises(ValueError, msg=repr(wrong)):
                editor.set_sequence_settings(width=1080, height=1920, fps=wrong)

    def test_the_footage_renders_while_claude_writes_the_page(self):
        # The proof run of 1 Dec: footage.mp4 took 17 and 33 minutes BEFORE Claude was asked, then the page 8-10
        # minutes. The page needs the file only once it is written, so both now run at the same time.
        import threading
        from pathlib import Path
        asked = threading.Event()
        seen = {}

        def render(project, out, *, cancel=None):
            seen["asked_during_render"] = asked.wait(5)  # The old order: never asked while this runs.
            return Path("footage.mp4")

        def claude_writes(*_args, **kwargs):
            asked.set()
            footage = kwargs["footage"]
            seen["footage"] = footage.path() if hasattr(footage, "path") else footage
        design = SimpleNamespace(story={"style": "06-warm-canvas", "beats": []})
        with mock.patch.object(agent_runtime, "_story_card", return_value=SimpleNamespace(id="warm")), \
                mock.patch.object(story_maker, "timeline_words", return_value=[]), \
                mock.patch.object(story_maker, "render_footage", side_effect=render), \
                mock.patch("broll.protected_spans", return_value=[]), \
                mock.patch.object(agent_runtime, "_story_folder", return_value=Path("story-folder")), \
                mock.patch("story_render.missing", return_value=""), \
                mock.patch.object(story_maker, "make_story", side_effect=claude_writes):
            agent_runtime.make_story(object(), wide_talk().project, design,
                                     SimpleNamespace(cold_open=None, removed=[]), None, SimpleNamespace(text=""), {},
                                     islamic=False)
        self.assertTrue(seen["asked_during_render"], "Claude was asked only after the footage render")
        self.assertEqual(seen["footage"], "footage.mp4")

    def test_later_footage_hands_on_its_error_and_stops_on_cancel(self):
        import threading
        with mock.patch.object(story_maker, "render_footage", side_effect=RuntimeError("no disk space")):
            later = story_maker.LaterFootage(object(), "f.mp4")
            with self.assertRaises(RuntimeError):
                later.path()

        def until_stopped(_project, _out, *, cancel=None):
            if not cancel.wait(10):
                return "f.mp4"
            raise InterruptedError("Stopped.")
        with mock.patch.object(story_maker, "render_footage", side_effect=until_stopped):
            later = story_maker.LaterFootage(object(), "f.mp4")
            later.stop()  # The story stopped early: the render is no longer needed.
            with self.assertRaises(InterruptedError):
                later.path()
            edit_cancel = threading.Event()
            later = story_maker.LaterFootage(object(), "f.mp4", cancel=edit_cancel)
            edit_cancel.set()  # The edit's own Cancel reaches the render.
            with self.assertRaises(InterruptedError):
                later.path()

    def test_a_story_is_placed_on_a_ratio_rate_timeline(self):
        editor = wide_talk()
        placed = editor.apply_story("Warm Canvas", [{"start_ms": 2000, "end_ms": 5000, "has_alpha": False,
                                                     "path": "C:/cutroom-fixture/story/beat-1.mp4",
                                                     "words": "the first step"}])
        clip = editor.project.clip(placed["clip_ids"][0])
        source = next(item for item in editor.project.sources if item.id == clip.source_id)
        self.assertAlmostEqual(source.fps, 59.94, places=2)


# ----------------------------------------------------------------------------- 2. the captions stay
class CaptionsStayTests(unittest.TestCase):
    def setUp(self):
        self.editor = wide_talk()
        self.project = self.editor.project
        self.payload = edit_compile.caption_payload(self.project, "", None)
        self.graphic = self.payload["graphic"]
        self.limit = 0.95 * self.project.height  # The safe margin's bottom line

    def face_on_the_words(self) -> dict:
        """A face whose head (with its beard) ends 30 px into the words at the captions' own place, all along."""
        y, h = float(self.graphic["y"]), float(self.graphic["height"])
        size = float(self.graphic.get("font_size") or 48)
        bottom = y + (h - 1.45 * size) / 2 + 30
        height = 300.0
        top = bottom - height * (1 + rules_engine.HEAD_MARGIN[1])
        return {at: [(810.0, top, 300.0, height)] for at in range(0, 20000, 1500)}

    def test_a_line_moved_off_a_face_stays_out_of_the_safe_margin(self):
        cues = [[1000, 4000, "The first step"], [5000, 8000, "is to listen"]]
        edit_compile._captions_off_faces(self.project, self.payload, cues, self.face_on_the_words(), {}, "")
        for cue in cues:
            at = cue[4]["y"] if len(cue) > 4 else float(self.graphic["y"])
            self.assertLessEqual(at + float(self.graphic["height"]), self.limit + 1, cue)
        command_layer.run(self.editor, "captions.insert_template", {"payload": self.payload, "cues": cues})
        self.assertEqual(margin_findings(self.editor.project), [], "no caption in the safe margin")

    def test_captions_with_a_place_in_the_margin_are_moved_not_refused(self):
        low = self.project.height - float(self.graphic["height"]) - 1  # 863 of 1080: where the old code put them
        cues = [[1000, 4000, "The first step", [], {"y": low}], [5000, 8000, "is to listen", [], {"y": low}],
                [9000, 12000, "to the teacher"]]
        step = Step("captions.insert_template", {"payload": self.payload, "cues": cues}, "Captions.", 0.8)
        ctx = Context(rules=[rule("safe_margins")], placeholders={}, known=None)
        result, _judged = agent_runtime.validate_steps(self.project, [step], ctx,
                                                       agent_runtime._check_context(self.project, ctx, "polish"))
        self.assertEqual(step.error, "", "the captions are not refused for a line near the edge")
        self.assertEqual(sum(1 for track in result.tracks if track.name == "Captions"), 1)
        self.assertEqual(margin_findings(result), [])
        moved = [cue[4]["y"] for cue in step.args["cues"] if len(cue) > 4]
        self.assertEqual(len(moved), 2)
        for at in moved:
            self.assertLessEqual(at + float(self.graphic["height"]), self.limit + 1)
        self.assertEqual(len(step.args["cues"][2]), 3, "a line without its own place keeps the payload's")
        self.assertIn("safe margin", step.reason)


if __name__ == "__main__":
    unittest.main()
