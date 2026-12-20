"""His basics wired into the edit (the coordinator's follow-up, 20 Nov 2026): Complete Edit runs the second,
repeat-keeping word pass (a smaller model on the processor); the face check knows when his hands are still; the
design's tools come after the compiler's new 1080x1920 frame; a retake whose words touch is cut at a measured quiet
dip (the owner's question 202, default) and only a retake; "colorgrade" in one word asks for the grade and the
grade takes the edit's motion look."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import agent_runtime  # noqa: E402
import auto_edit_ui  # noqa: E402
import edit_brief  # noqa: E402
import edit_compile  # noqa: E402
import rules_engine  # noqa: E402
import speech_cleanup  # noqa: E402
import transcription  # noqa: E402
from auto_plan import Step  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from media_engine import discover_tools, probe_media  # noqa: E402
from project import Editor, Project  # noqa: E402
from tests.test_owner_basics import heard, paused_talk, talk, timed  # noqa: E402
from tests.test_speech_timing import levels  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class TakeModelTests(unittest.TestCase):
    def test_the_best_model_on_the_graphics_card_a_small_one_on_the_processor(self):
        folder = Path(tempfile.mkdtemp(prefix="cutroom-take-model-"))
        models = [folder / name for name in ("ggml-large-v3-turbo-q5_0.bin", "ggml-small.bin", "ggml-base.bin")]
        with mock.patch.object(transcription, "available_models", return_value=models), \
                mock.patch.object(transcription, "has_whisper_filter", return_value=True):
            with mock.patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "gpu"}):
                self.assertEqual(transcription.take_model(folder), models[0])
            with mock.patch.dict(os.environ, {"CUTROOM_AI_DEVICE": "cpu"}):
                self.assertEqual(transcription.take_model(folder), models[1])
        with mock.patch.object(transcription, "available_models", return_value=[]):
            self.assertIsNone(transcription.take_model(folder))


def _wait(app, condition, seconds=120):
    import time
    deadline = time.perf_counter() + seconds
    while time.perf_counter() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


class CompleteEditTakePassTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-take-pass-"))
        cls.talk = cls.folder / "talk.mp4"
        ffmpeg, _probe = discover_tools()
        tone = "sine=frequency=300:sample_rate=48000"
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=320x180:r=30:d=6.5", "-f", "lavfi", "-i", f"{tone}:duration=6.5",
                        "-filter_complex", "[1:a]volume='if(between(t,1,3)+between(t,4,5.5),0,1)':eval=frame[a]",
                        "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
                        "-shortest", str(cls.talk)], check=True, capture_output=True, timeout=120,
                       creationflags=NO_WINDOW)

    def run_edit(self, model):
        import main_window
        window = main_window.MainWindow(data_dir=self.folder / f"appdata-{uuid.uuid4().hex[:8]}",
                                        offer_recovery=False)
        window._error = mock.Mock()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        self.addCleanup(window.editor.mark_saved)
        editor = Editor(Project.new("Talk"))
        editor.set_sequence_settings(width=320, height=180, fps=30)
        source_id = editor.add_source(probe_media(self.talk))
        editor.set_source_transcript(source_id, [[0, 3900, "one two three"]],
                                     [[0, 950, "one"], [950, 2900, "two"], [3000, 3900, "three"]])
        editor.add_clip(source_id, "v1", start_ms=0, in_ms=0, duration_ms=6500)
        window.editor.reset(editor.project, saved=True)
        window._refresh()
        window.auto_edit.settings.choose("plan", "ollama", "qwen3:4b")
        plan = {"summary": "Nothing", "steps": [{"cmd": "timeline.extract", "args_json": json.dumps(
            {"start_ms": 4200, "end_ms": 5300}), "reason": "a pause", "confidence": 0.9}]}
        provider = mock.Mock(id="scripted", model="test")
        provider.complete_json.side_effect = lambda *args, **kwargs: json.loads(json.dumps(plan))
        controller = window.auto_edit
        with mock.patch.object(controller.settings, "provider", return_value=provider), \
                mock.patch.object(auto_edit_ui, "ask_finish_choice", return_value="preview"), \
                mock.patch.object(QMessageBox, "exec", side_effect=AssertionError("no question")), \
                mock.patch.object(transcription, "take_model", return_value=model), \
                mock.patch.object(speech_cleanup, "prepare_takes", return_value={}) as prepared:
            controller.complete_edit("clean_talk")
            self.assertTrue(_wait(self.app, lambda: controller.job is None
                                  and (controller.last_change or window._error.called)))
        window._error.assert_not_called()
        return prepared

    def test_complete_edit_hears_each_take_before_it_plans(self):
        prepared = self.run_edit(Path("ggml-small.bin"))
        self.assertEqual(prepared.call_count, 1)
        args, kwargs = prepared.call_args
        self.assertEqual(args[1], Path("ggml-small.bin"))
        self.assertEqual([Path(path) for path in kwargs["paths"]], [self.talk])

    def test_without_a_speech_model_no_second_pass(self):
        self.assertEqual(self.run_edit(None).call_count, 0)


class StillHandsTests(unittest.TestCase):
    def test_the_check_context_knows_when_his_hands_are_still(self):
        ctx = agent_runtime.Context(rules=[], placeholders={}, known=None)
        self.assertNotIn("still_hands", agent_runtime._check_context(Project.new("x"), ctx))
        store = mock.Mock()
        ctx = agent_runtime.Context(rules=[], placeholders={}, known=None, vision_store=store)
        still = agent_runtime._check_context(Project.new("x"), ctx)["still_hands"]
        with mock.patch.object(edit_compile, "hands_moving", return_value=False) as moving:
            self.assertTrue(still("project", 1500, [(1, 2, 3, 4)]))
        moving.assert_called_once_with("project", store, 1500, [(1, 2, 3, 4)])
        with mock.patch.object(edit_compile, "hands_moving", return_value=None):
            self.assertFalse(still("project", 1500, []), "Not seen: he is taken to gesture")

    def test_a_card_on_his_hands_is_fine_while_he_holds_them_still(self):
        from effects import Graphic
        from tests.test_rules_engine import rule_for, seen_now, talk_project
        face = (760, 300, 300, 380)
        editor, _talk = talk_project()
        card = editor.add_graphic(Graphic(kind="text", text="Patience", x=700, y=800, width=420, height=120),
                                  "v2", 0, 3000, name="Title")
        rule = rule_for("faces")
        seen = seen_now(editor.project, {1500: [face]})
        found = rules_engine.findings(editor.project, [rule], {"vision": seen, "notes": [],
                                                               "still_hands": lambda *_args: False})
        self.assertEqual([finding.key for finding in found], [f"face:{card}"])
        self.assertEqual(rules_engine.findings(editor.project, [rule], {"vision": seen, "notes": [],
                                                                        "still_hands": lambda *_args: True}), [])


class ToolOrderTests(unittest.TestCase):
    def test_the_design_tools_come_after_the_new_frame(self):
        frame = Step("sequence.settings", {"width": 1080, "height": 1920, "fps": 30}, "frame", 0.9)
        words = Step("media.attach_transcript", {"source_id": "s", "cues": []}, "words", 0.9)
        cut = Step("timeline.extract_many", {"ranges": [[0, 100]]}, "cut", 0.7)
        compiled = edit_compile.Compiled([frame, words, cut], [], [], [], None, 1000, [[2]])
        tool = Step("effect.color_match", {"clip_id": "c"}, "tool", 0.8)
        steps = agent_runtime._with_tools(compiled, [tool])
        self.assertEqual([step.reason for step in steps], ["frame", "tool", "words", "cut"])
        self.assertEqual(compiled.groups, [[3]], "The cut's group moved past the tool")
        steps = agent_runtime._with_tools(compiled, [])
        self.assertEqual(compiled.groups, [[2]], "Planned again without the tool: back")
        plain = edit_compile.Compiled([cut], [], [], [], None, 1000, [[0]])
        self.assertEqual([step.reason for step in agent_runtime._with_tools(plain, [tool])], ["tool", "cut"])
        self.assertEqual(plain.groups, [[1]])


class QuietDipTests(unittest.TestCase):
    def test_a_short_dip_between_two_words(self):
        # IMG_7232 at 11.9 s: speech about -28 dB, a 50 ms dip to -49 dB between "گی" and "تو".
        sound = [-28.0] * 300
        for index, value in zip(range(150, 156), (-40, -41, -45, -49, -46, -41)):
            sound[index] = float(value)
        found = transcription.quiet_dips(sound, 1300, 1700)
        self.assertEqual(found, [(1500, 1560, 1535)])
        sound[152:154] = [-35.0, -35.0]
        self.assertEqual(transcription.quiet_dips(sound, 1300, 1700), [], "Two 20 ms dips are no 40 ms dip")
        shallow = [-28.0] * 300
        shallow[150:156] = [-39.0] * 6
        self.assertEqual(transcription.quiet_dips(shallow, 1300, 1700), [], "Under 15 dB deep: no dip")


class DipRetakeTests(unittest.TestCase):
    """IMG_7232: "... پڑے گی | تو یہ سچویشن (pause) تو یہ سچویشن بہت ...": the first saying touches the word
    before it; only a 50 ms dip lies between them."""

    def setUp(self):
        patcher = mock.patch.dict(rules_engine.RETAKE_CUTS, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def project(self, dip=True):
        before = timed(0, "money will not be needed".split())                 # 0 - 1500
        first = timed(1500, "then this situation".split())                     # 1500 - 2400, touching
        again = timed(3000, "then this situation is very alarming".split())   # 3000 - 4800
        rest = timed(5400, "we must think about it".split())                   # 5400 - 6900
        main = before + first + again + rest
        editor = talk(main, duration=12000)
        loud = [(0, 1490), (1530, 2400), (3000, 4800), (5400, 6900)] if dip else [(0, 2400), (3000, 4800),
                                                                                  (5400, 6900)]
        takes = [(0, 2400), (3000, 4800), (5400, 6900)]
        sound = heard(takes, main, loud)
        sound.levels = [value if value > -50 else -60.0 for value in sound.levels]
        return editor, main, sound

    def compiled(self, editor, sound):
        path = str(editor.project.sources[0].path)
        brief = edit_brief.build_brief(editor.project, parse_instruction("a calm bayan with captions"))
        playbook = edit_compile.load_playbook(brief.style)
        with mock.patch.dict(speech_cleanup.TAKES, {path: sound}):
            return edit_compile.compile_plan(editor.project, brief, playbook,
                                             edit_compile.default_choices(brief, playbook),
                                             instruction=brief.instruction)

    def test_a_retake_whose_words_touch_is_cut_at_the_dip_and_passes_the_cut_rule(self):
        import command_catalog
        from tests.test_rules_engine import rule_for
        command_catalog.install_commands()
        editor, _main, sound = self.project()
        made = self.compiled(editor, sound)
        retake = [step for step in made.steps if "earlier take" in step.reason]
        self.assertEqual(len(retake), 1, made.notes)
        (start, end), = [tuple(item) for item in retake[0].args["ranges"]]
        self.assertTrue(1490 <= start <= 1530, start)
        self.assertEqual(end, 3000 - 150, "The other side keeps the handle in the pause")
        path = str(editor.project.sources[0].path)
        self.assertEqual(rules_engine.RETAKE_CUTS, {path: {start}})
        editor.extract_ranges([[start, end]])
        rule = rule_for("cut_inside_word")
        self.assertEqual(rules_engine.findings(editor.project, [rule], {}), [], "Only the dip point passes")
        rules_engine.RETAKE_CUTS.clear()
        self.assertTrue(rules_engine.findings(editor.project, [rule], {}), "Without the exception it is refused")

    def test_no_dip_no_cut_and_the_rule_still_holds_for_every_other_cut(self):
        editor, _main, sound = self.project(dip=False)
        made = self.compiled(editor, sound)
        self.assertFalse([step for step in made.steps if "earlier take" in step.reason])
        self.assertTrue(any("said again were left in" in note for note in made.notes), made.notes)
        self.assertEqual(rules_engine.RETAKE_CUTS, {})


class ColourAskTests(unittest.TestCase):
    def test_colorgrade_in_one_word_asks_for_the_grade(self):
        for words in ("colorgrade the videos", "colourgrading please", "color grade"):
            self.assertIn("color_grade", parse_instruction(words).intents, words)

    def test_the_grade_takes_the_edit_s_motion_look(self):
        import craft_steps
        editor = paused_talk(20)
        brief = edit_brief.build_brief(editor.project, parse_instruction("captions"))
        playbook = {**edit_compile.load_playbook(brief.style), "look": {"motion_look": "gold_navy"}}
        with mock.patch.object(craft_steps, "crafts", wraps=craft_steps.crafts) as crafts:
            edit_compile.compile_plan(editor.project, brief, playbook, edit_compile.default_choices(brief, playbook))
        self.assertEqual(crafts.call_args.kwargs["look"], "gold_navy")


class TakeWordTests(unittest.TestCase):
    def test_a_word_whisper_put_just_before_its_take_belongs_to_it(self):
        takes = speech_cleanup.take_words([(0, 2000), (3000, 5000)],
                                          [[100, 500, "one"], [2900, 2990, "two"], [3000, 3400, "three"],
                                           [2400, 2500, "far"]])
        self.assertEqual([word for *_times, word in takes[1][2]], ["two", "three"])
        self.assertEqual(sum(len(words) for _low, _high, words in takes), 3, "A word far from every take: none")


if __name__ == "__main__":
    unittest.main()
