"""The owner's proof run of 20 Nov 2026 (scratchpad proof2: IMG_7232 / 7233 / 7230 / 7188 edited with his words):
the faults it showed, each fixed here and checked against the old behaviour.

1. Claude's review took out the edit's animations and nobody could see why: every review answer is journaled with
   the edit, "What Vidu used" names each clip removed or moved with Claude's reason and every fix in full, and the
   review request asks a professional to FIX a weak animation (he asked for motion graphics) before removing it.
2. B-roll and mixes were refused whole for "Captions and shot changes": a mix's edges are no hard cut, the B-roll's
   edge moves so the caption ends 2 frames before it, and caption word cards change clear of a hard cut.
3. A model's true / false strength in audio.processing means on / off.
4. The "Kept: ..." note once, however many times the plan is checked.
5. "What Vidu used" says Enhance Speech when it ran.
6. No caption leaves one word alone on its last line (the drawn lines; the compiler's line split).
7. A caption whose key word grows keeps its first line where the plain captions have theirs (off the face).

Generated projects and fake providers only: nothing reaches the network."""

import json
import os
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import agent_runtime
import auto_plan
import caption_styles
import command_catalog
import command_layer
import edit_compile
import review_loop
import rules_engine
from agent_runtime import Context, Trace
from auto_plan import Plan, Step
from project import Editor, Project, Source, Track
from tests.test_review_loop import ACCEPT, ScriptedClaude, card_id, fake_looker, real_validate, talk


def setUpModule():
    global APP
    APP = QApplication.instance() or QApplication([])
    command_catalog.install_commands()


def rule(check: str, **action):
    """An active starter rule of ``check``."""
    starter = next(item for item in rules_engine.STARTER if item["action"].get("check") == check)
    made = rules_engine.Rule.from_dict(starter)
    made.action = {**made.action, **action}
    return made


def vertical_talk(duration_ms: int = 20000) -> tuple[Editor, str, Source]:
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 60000, True, True, 1080, 1920, 30.0)
    clip = editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration_ms)
    return editor, clip, source


def drawn_lines(graphic) -> list[str]:
    """The caption's lines as the renderer lays them out (graphics_renderer.text_document)."""
    from graphics_renderer import text_document
    document, _top = text_document(graphic)
    document.size()
    lines, block = [], document.begin()
    while block.isValid():
        layout = block.layout()
        for number in range(layout.lineCount()):
            line = layout.lineAt(number)
            text = block.text()[line.textStart():line.textStart() + line.textLength()]
            if text.split():
                lines.append(text)
        block = block.next()
    return lines


# ----------------------------------------------------------------------------- 1. the review
class ReviewKeepsTheAnimationsTests(unittest.TestCase):
    def rounds(self, claude, editor, save=None):
        def apply(steps, number):
            auto_plan.apply_plan(editor, Plan("polish", f"round {number}", list(steps)), list(range(len(steps))))
            return True
        with tempfile.TemporaryDirectory() as folder:
            return review_loop.run(claude, words="motion graphics animation please", did=["Captions, one card."],
                                   project_now=lambda: editor.project, validate=real_validate, apply=apply,
                                   folder=folder, rounds=2, looker=fake_looker([]), save=save)

    def test_every_answer_is_journaled_and_each_removal_is_named_with_its_reason(self):
        editor = talk()
        card = card_id(editor.project)
        captions = [{"cmd": "captions.add", "why": f"the missing words {number}",
                     "args_json": json.dumps({"at_ms": 10000 + number * 1000, "text": f"word {number}",
                                              "duration_ms": 900})} for number in range(5)]
        answer = {"verdict": "fix", "seen": "A card on his mouth at 0:04.", "problems": ["The card covers his mouth."],
                  "tools": captions, "move": [],
                  "remove": [{"clip_id": card, "reason": "covers his face", "why": "it sits on his mouth"}]}
        saved = []
        result = self.rounds(ScriptedClaude([answer, ACCEPT]), editor,
                             save=lambda rounds: saved.append(json.loads(json.dumps(rounds))))
        self.assertTrue(saved, "the rounds are saved as they go")
        first = saved[-1][0]
        self.assertEqual(first["answer"]["remove"][0]["why"], "it sits on his mouth", "Claude's whole answer kept")
        self.assertEqual(first["seen"], "A card on his mouth at 0:04.")
        lines = review_loop.round_lines(result)
        text = "\n".join(lines)
        self.assertIn("Cutroom applied 6", lines[0])
        self.assertEqual(sum(1 for line in lines if line.startswith("  - done: ")), 6, "every fix, not 4 of them")
        self.assertIn('removed the picture "card.png" (0:04.0-0:07.0) - Claude\'s reason: covers his face: it sits '
                      'on his mouth', text)
        self.assertIn('captions.add {"at_ms": 14000, "text": "word 4", "duration_ms": 900}', text)
        used = "\n".join(review_loop.used_lines(Plan("polish", "x", []), [],
                                                mock.Mock(used={}, review=[result], usage=[]), editor.project))
        self.assertIn("  - done: removed the picture \"card.png\"", used)
        journal = json.loads(review_loop.journal_text(result, trace_id="run-1"))
        self.assertEqual(journal["trace"], "run-1")
        self.assertEqual(journal["rounds"][0]["answer"]["remove"][0]["reason"], "covers his face")

    def test_the_window_writes_the_review_beside_the_edits_plan(self):
        import vidu_window
        journal = mock.Mock()
        auto = mock.Mock(journal=journal, _complete_job=mock.Mock(id="abc123def456"))
        save = vidu_window.ViduController._journal_of(auto, Trace("run-7", "polish"))
        save({"rounds": [{"round": 1, "answer": {"remove": [{"why": "on his mouth"}]}}], "outcome": "accepted"})
        job_id, name, text = journal.save_text.call_args.args
        self.assertEqual((job_id, name), ("abc123def456", review_loop.REVIEW_FILE))
        self.assertIn("on his mouth", text)
        self.assertEqual(json.loads(text)["trace"], "run-7")

    def test_the_request_asks_to_fix_a_weak_animation_before_removing_it(self):
        clips = [{"id": "m1", "track": "Motion overlay", "start_ms": 2000, "end_ms": 4200,
                  "what": "Pill label: AI jobs", "kind": "animation"}]
        measured = review_loop.Measured(seconds=20, size=(1080, 1920), vertical=True, talk=True, captions=5)
        text = review_loop.request("use contract color motion graphics animation", ["Captions."], measured, clips,
                                   number=1, rounds=3, sheets=0)
        self.assertIn("m1: Pill label: AI jobs (animation)", text)
        self.assertIn("the owner asked for motion graphics", text)
        self.assertIn("A professional FIXES a weak animation", text)
        self.assertIn("On the turban or above the head is NOT on his face", text)
        self.assertIn("clip.transform", text)
        schema = review_loop.schema(["clip.transform"])
        remove = schema["properties"]["remove"]["items"]
        self.assertIn("reason", remove["required"], "a removal names a professional's reason")
        self.assertEqual(remove["properties"]["reason"]["enum"], list(review_loop.REMOVE_REASONS))
        self.assertEqual(review_loop.added_clips(talk().project)[0]["kind"], "picture")


# ----------------------------------------------------------------------------- 2. captions and picture changes
class CaptionsAndPictureChangesTests(unittest.TestCase):
    def caption(self, editor, at_ms, duration_ms, text="some words") -> str:
        return command_layer.run(editor, "captions.add", {"at_ms": at_ms, "text": text, "duration_ms": duration_ms})

    def gaps(self, project):
        return {finding.key for finding in rules_engine.findings(project, [rule("caption_cut_gap")], {},
                                                                  cheap_only=True)}

    def test_a_mix_is_no_hard_cut_but_a_hard_cut_still_counts(self):
        editor, first, source = vertical_talk(5000)
        second = editor.add_clip(source.id, "v1", start_ms=5000, in_ms=20000, duration_ms=5000)
        editor.add_clip(source.id, "v1", start_ms=10000, in_ms=40000, duration_ms=5000)
        editor.add_transition(first, second, "cross_dissolve", 200)
        mixed = self.caption(editor, 3000, 1960)       # Ends 2 frames after the dissolve's first edge (4.9 s)
        hard = self.caption(editor, 8000, 2030)        # Ends 1 frame after the hard cut at 10 s
        self.assertNotIn(4900, rules_engine._cuts(editor.project), "the dissolve's edges are no cut")
        self.assertNotIn(5100, rules_engine._cuts(editor.project))
        self.assertIn(10000, rules_engine._cuts(editor.project))
        keys = self.gaps(editor.project)
        self.assertFalse([key for key in keys if mixed in key], keys)
        self.assertIn(f"gap:{hard}:10000", keys)

    def test_the_broll_edge_moves_so_the_caption_ends_two_frames_before_it(self):
        editor, talk_clip, _source = vertical_talk()
        photo = editor.add_source(Source(uuid.uuid4().hex, "photo.jpg", "photo.jpg", "Image", 5000, True, False,
                                         1080, 1920, 0.0))
        self.caption(editor, 2000, 2060, "the words before")  # Ends at 4.06 s, 2 frames into a B-roll at 4.0 s
        step = Step("broll.apply", {"clip_id": talk_clip, "proposals": [
            {"anchor": "robots", "at_ms": 4000, "duration_ms": 3000, "source_id": photo, "in_ms": 0, "score": 0.8,
             "method": "stock", "origin": "openverse", "licence": "CC BY", "credit": "x"}]}, "B-roll.", 0.8)
        ctx = Context(rules=[rule("caption_cut_gap")], placeholders={}, known=None)
        result, _judged = agent_runtime.validate_steps(editor.project, [step], ctx,
                                                       agent_runtime._check_context(editor.project, ctx, "polish"))
        self.assertEqual(step.error, "", "the B-roll is not refused for a caption 2 frames into it")
        start = step.args["proposals"][0]["at_ms"]
        self.assertEqual(start, 4127, "the insert starts 2 frames after the caption ends")
        self.assertEqual(start + step.args["proposals"][0]["duration_ms"], 7000, "its end stays")
        self.assertEqual(self.gaps(result), set())
        self.assertIn("B-roll edge(s) moved", step.reason)

    def test_word_cards_change_clear_of_a_hard_cut(self):
        frame = 1000 / 30
        editor, _first, source = vertical_talk(1450)
        editor.add_clip(source.id, "v1", start_ms=1450, in_ms=20000, duration_ms=5000)
        cues = [[0, 3000, "one two three four five six"]]  # Without word times the second card starts at 1.5 s.
        payload = edit_compile.caption_payload(editor.project, "shorts", None)
        command_layer.run(editor, "captions.insert_template", {"payload": payload, "cues": cues})
        command_layer.run(editor, "captions.apply_style", {"style": "word_pop"})
        self.assertEqual(self.gaps(editor.project), set(), "no card ends 2 frames into the new shot")
        made = caption_styles.cards("one two three four five six", [], 3000, 3, cuts=[1450], frame_ms=frame)
        self.assertAlmostEqual(made[1][0], 1450 - 2 * frame, delta=1, msg=made)


# ----------------------------------------------------------------------------- 3-5. the voice and the notes
class VoiceAndNotesTests(unittest.TestCase):
    def test_true_means_on_and_false_off_in_audio_processing(self):
        editor, clip, _source = vertical_talk()
        command_layer.run(editor, "audio.processing", {"clip_id": clip, "values": {
            "deess": True, "compress": True, "gate_db": False, "highpass_hz": 80}})
        values = editor.project.clip(clip).audio_processing
        self.assertEqual(values["deess"], 25)
        self.assertEqual(values["compress"], 1)
        self.assertNotIn("gate_db", values)
        with self.assertRaises(Exception):  # A setting with no "on" stays strict.
            command_layer.run(editor, "audio.processing", {"clip_id": clip, "values": {"noise_floor_db": True}})

    def test_the_kept_note_is_said_once_however_often_the_plan_is_checked(self):
        editor, _clip, _source = vertical_talk()
        payload = edit_compile.caption_payload(editor.project, "shorts", None)
        cues = [[0, 2000, "first words here"], [2000, 3000, "these words go fast"], [3000, 6000, "and slow"]]
        step = Step("captions.insert_template", {"payload": payload, "cues": cues}, "Captions.", 0.8)
        ctx = Context(rules=[rule("caption_reading_speed", max_cps=15.0)], placeholders={}, known=None)
        ctx.rules[0].version = 2
        for _check in range(3):
            agent_runtime.validate_steps(editor.project, [step], ctx,
                                         agent_runtime._check_context(editor.project, ctx, "captions"))
        self.assertEqual(step.error, "")
        self.assertEqual(step.reason.count(agent_runtime.KEPT_MARK), 1, step.reason)
        notes = agent_runtime.lost_notes([step])
        self.assertEqual(len(notes), 1)
        self.assertNotIn(agent_runtime.KEPT_MARK, notes[0])
        old = Step("captions.insert_template", {}, "Captions. Kept: 2 lines fast. Kept: 2 lines fast.", 0.8)
        self.assertEqual(agent_runtime.lost_notes([old]), ["2 lines fast."], "a plan saved before says it once")

    def test_what_vidu_used_names_enhance_speech_when_it_ran(self):
        editor, clip, _source = vertical_talk()
        track = Track(uuid.uuid4().hex, "Enhanced voice", "Audio")
        editor.project.tracks.append(track)
        wav = editor.add_source(Source(uuid.uuid4().hex, "voice.wav", "voice.wav", "Audio", 20000, False, True,
                                       0, 0, 0.0))
        for start in (0, 6000):
            editor.add_clip(wav, track.id, start_ms=start, in_ms=start, duration_ms=5000)
        steps = [Step("audio.processing", {"clip_id": clip, "values": {"highpass_hz": 80, "mid_db": 3}}, "x", 0.8)]
        trace = Trace("run-1", "polish")
        lines = review_loop.used_lines(Plan("polish", "x", steps), [0], trace, editor.project)
        voice = next(line for line in lines if line.startswith("- The voice:"))
        self.assertIn("Enhance Speech", voice)
        self.assertIn("2 clip(s)", voice)


# ----------------------------------------------------------------------------- 6-7. the caption lines
class CaptionLinesTests(unittest.TestCase):
    def project(self):
        project = Project.new("Lines")
        project.width, project.height = 1080, 1920
        return project

    def test_no_word_is_left_alone_on_the_last_line(self):
        spec = caption_styles.resolve("clean_nastaliq")
        for text in ("چیز نوٹ کی ہے کہ اے", "آج میں ایک بہت عجیب", "اگلے چار پانچ سال تک"):
            graphic = caption_styles.style_graphic(spec, self.project(), text)
            lines = drawn_lines(graphic)
            self.assertGreaterEqual(len(lines), 2, lines)
            self.assertGreater(len(lines[-1].split()), 1, lines)
            self.assertEqual(graphic.text, text, "the words never change")

    def test_the_compilers_line_split_leaves_no_word_alone(self):
        self.assertEqual(edit_compile.split_lines("alpha beta gamma delta epsilon".split(), 22),
                         ["alpha beta gamma", "delta epsilon"], "not 'alpha beta gamma delta' / 'epsilon'")
        self.assertEqual(edit_compile.split_lines("aa bb cc dd ee".split(), 11), ["aa bb cc", "dd ee"])
        self.assertEqual(edit_compile.split_lines("short words".split(), 30), ["short words"])

    def test_a_key_word_caption_keeps_its_first_line_off_the_face(self):
        editor, _clip, _source = vertical_talk(9000)
        cues = [[0, 1113, "How can a"], [1113, 3340, "video editor make"], [3695, 5164, "money without"],
                [5164, 6547, "wasting his life away"], [6547, 8443, "watching tutorials?"]]
        payload = edit_compile.caption_payload(editor.project, "shorts", None)
        command_layer.run(editor, "captions.insert_template", {"payload": payload, "cues": cues})
        command_layer.run(editor, "captions.apply_style", {"style": "gold_caps"})
        tracks = {track.id for track in editor.project.tracks if track.name.startswith("Caption")}
        graphics = [editor.project.source(clip.source_id).graphic for clip in editor.project.clips
                    if clip.track_id in tracks]
        from graphics_renderer import text_document

        def edges(graphic):
            document, top = text_document(graphic)
            return graphic.y + top, graphic.y + top + document.size().height()
        plain = [edges(graphic)[0] for graphic in graphics if not graphic.emphasis_words]
        marked = [graphic for graphic in graphics if graphic.emphasis_words]
        self.assertTrue(plain and marked)
        for graphic in marked:
            top, bottom = edges(graphic)
            self.assertGreaterEqual(top, min(plain) - 2, (graphic.text, top, plain))
            self.assertLessEqual(bottom, 0.78 * 1920 + 1, "above the platform's buttons")


# ----------------------------------------------------------------------------- 8. the draft's self-check
OVERLAY = Step("graphic.insert_motion_overlay", {"preset": "pill_label", "text": "نے دنیا کی تمام جابز",
                                                 "start_ms": 2050, "duration_ms": 2200, "x": 0.5, "y": 0.1946,
                                                 "size": 0.075}, "pill", 0.8)


class SeeingModel:
    id, model, supports_images, last_usage = "claude_cli", "opus", True, None

    def __init__(self, answer):
        self.answer, self.prompts = answer, []

    def complete_json(self, system, prompt, schema, **options):
        self.prompts.append((prompt, schema))
        return self.answer


def problem(step, fix, *, reason="not a removal", words="", start_ms=-1, what="It sits on his turban."):
    return {"frame": 1, "step": step, "what": what, "fix": fix, "reason": reason, "words": words,
            "start_ms": start_ms}


class SelfCheckFixesFirstTests(unittest.TestCase):
    def test_the_request_and_answer_form_fix_before_they_remove(self):
        import self_check
        text = self_check.request([(3000, 0)], [OVERLAY], "AI took all the jobs", "motion graphics animation")
        self.assertIn("The owner asked for motion graphics", text)
        self.assertIn("A graphic on his turban or above his head is NOT on his face", text)
        self.assertIn("FIX a weak graphic before you remove it", text)
        item = self_check.SCHEMA["properties"]["problems"]["items"]
        self.assertEqual(item["properties"]["reason"]["enum"][:-1], list(review_loop.REMOVE_REASONS))
        for fix in ("move_left", "move_right", "bigger", "new_words", "retime"):
            self.assertIn(fix, item["properties"]["fix"]["enum"])

    def test_a_removal_without_a_professional_reason_is_not_made_and_the_fixes_change_the_piece(self):
        import self_check
        model = SeeingModel({"problems": [problem(0, "remove", reason="not a removal"),
                                          problem(1, "new_words", words="AI and jobs"),
                                          problem(2, "retime", start_ms=9000),
                                          problem(3, "move_left"), problem(3, "bigger")]})
        steps = [OVERLAY, OVERLAY, OVERLAY, OVERLAY]
        answers = []
        with mock.patch.object(self_check, "render", side_effect=lambda _p, times, folder: [
                f"{folder}/check_{n}.png" for n in range(1, len(times) + 1)]):
            found = self_check.review(model, mock.Mock(duration_ms=20000), steps, words="motion graphics",
                                      answers=answers)
        self.assertEqual(answers[0]["answer"]["problems"][0]["reason"], "not a removal", "the whole answer kept")
        self.assertEqual(found[0].fix, "ok", "no reason, no removal")
        fixed, removed, notes = self_check.apply(steps, found)
        self.assertEqual(removed, set())
        self.assertEqual(fixed[1].args["text"], "AI and jobs")
        self.assertEqual(fixed[2].args["start_ms"], 9000)
        self.assertAlmostEqual(fixed[3].args["x"], 0.35)
        self.assertEqual(OVERLAY.args["text"], "نے دنیا کی تمام جابز", "the original step is not changed")
        gone = self_check.apply([OVERLAY], [self_check.Problem(1, 0, "A box on his mouth.", "remove",
                                                               reason="covers his face")])
        self.assertEqual(gone[1], {0})
        self.assertIn("covers his face: A box on his mouth.", gone[2][0])

    def test_the_answers_are_journaled_and_what_vidu_used_lists_the_removals(self):
        import self_check
        from edit_brief import parse_instruction
        from edit_journal import RecordingProvider
        journal = mock.Mock()
        model = SeeingModel({"problems": [problem(0, "remove", reason="does not match his words",
                                                  what="It shows a time he never says.")]})
        provider = RecordingProvider(model, journal, "abc123def456")
        trace = Trace("run-9", "polish")
        compiled = mock.Mock(notes=[])
        light = Context(rules=[], placeholders={}, instruction=parse_instruction("use motion graphics animation"))
        steps = [Step(OVERLAY.cmd, dict(OVERLAY.args), "pill", 0.8)]
        with mock.patch.object(self_check, "render", side_effect=lambda _p, times, folder: [
                f"{folder}/check_{n}.png" for n in range(1, len(times) + 1)]), \
                mock.patch.object(agent_runtime, "validate_steps", return_value=(mock.Mock(), {})):
            agent_runtime._self_check(provider, talk().project, steps, mock.Mock(duration_ms=20000), {}, light, {},
                                      compiled, None, None, trace)
        self.assertIn("THE OWNER'S WORDS: \"use motion graphics animation\"", model.prompts[0][0])
        saved = [call.args for call in journal.save_text.call_args_list if call.args[1] == "self_check.json"]
        self.assertTrue(saved, "the self-check's answer beside the edit's plan")
        self.assertIn("It shows a time he never says.", saved[0][2])
        self.assertEqual(trace.used["self_check"][0]["reason"], "does not match his words")
        lines = review_loop.self_check_lines(trace.used["self_check"])
        self.assertIn("removed step 0 (graphic.insert_motion_overlay \"نے دنیا کی تمام جابز\") - Claude's reason: "
                      "does not match his words: It shows a time he never says.", "\n".join(lines))


# ----------------------------------------------------------------------------- 9. captions off the chin
class CaptionsOffTheChinTests(unittest.TestCase):
    def setUp(self):
        self.editor, _clip, _source = vertical_talk()
        self.payload = edit_compile.caption_payload(self.editor.project, "shorts", None)
        self.graphic = self.payload["graphic"]

    def face_ending(self, bottom: float) -> dict:
        """A face map whose head (the face with its margins: beard, chin) ends at ``bottom`` px all along."""
        height = 400.0
        top = bottom - height * (1 + 2 * rules_engine.HEAD_MARGIN[1]) + height * rules_engine.HEAD_MARGIN[1]
        return {at: [(340.0, top, 400.0, height)] for at in range(0, 20000, 1500)}

    def test_a_caption_whose_words_touch_the_beard_goes_lower_and_one_clear_of_it_stays(self):
        y, h = float(self.graphic["y"]), float(self.graphic["height"])
        size = float(self.graphic.get("font_size") or 48)
        words_top = y + (h - 1.45 * size) / 2      # One line of words in the middle of the box
        for beard, moves in ((words_top + 30, True), (words_top - 20, False)):
            cues = [[4000, 6000, "the words"]]
            edit_compile._captions_off_faces(self.editor.project, self.payload, cues, self.face_ending(beard), {},
                                             "shorts")
            at = cues[0][4]["y"] if len(cues[0]) > 4 else y
            self.assertGreaterEqual(at + (h - 1.45 * size) / 2, beard, ("the words below his beard", beard, cues))
            self.assertEqual(at > y, moves, cues)
            self.assertLessEqual(at + h, 0.8 * 1920, "above the platform's buttons")

    def test_captions_over_a_card_never_go_up_onto_his_chin(self):
        y = float(self.graphic["y"])
        faces = self.face_ending(y + 60)   # The words above a card at 76 % would sit on his beard.
        cues = [[8665, 9879, "How does an"]]
        captions = [Step("captions.insert_template", {"payload": self.payload, "cues": cues}, "", 0.8)]
        cards = [Step("engine.render_layer", {"composition": "b1v03/LinkRows", "start_ms": 8665,
                                              "props": {"y": 0.76, "size": 0.29}}, "", 0.8)]
        moved = edit_compile._captions_above_cards(self.editor.project, captions, cards, faces, {})
        self.assertEqual(moved, 0)
        self.assertEqual(len(cues[0]), 3, "it stays where it was")
        self.assertEqual(edit_compile._captions_above_cards(self.editor.project, captions, cards), 1,
                         "without a face map it still goes above the card")


# ----------------------------------------------------------------------------- 10. the pieces' words
class PieceWordsTests(unittest.TestCase):
    def test_a_piece_shows_a_whole_phrase_never_a_broken_piece(self):
        import preset_registry
        said = {"اے آئی نے دنیا کی تمام جابز کو ختم کر دیا ہے": "دنیا کی تمام جابز",
                "ایلن مس نے کہا ہے کہ": "ایلن مس", "تو اگلے چار پانچ سال تک": "اگلے چار پانچ سال",
                "and you will see the result": "see the result", "don't give up": "don't give up"}
        for text, shown in said.items():
            self.assertEqual(preset_registry._phrase(text), shown, text)

    def test_rows_show_the_people_he_names_never_sample_names(self):
        import preset_registry
        import remotion_pieces
        line = "How does an editor start working with clients"
        filled = preset_registry.fill(preset_registry.record("moment.link_rows"), line)
        self.assertEqual(filled["args"]["params"], {"rows": [{"title": "Clients", "note": ""}]})
        step = Step("graphic.insert_ui_moment", {"moment": "link_rows", "start_ms": 8665, **filled["args"]}, "x", 0.8)
        with mock.patch.object(remotion_pieces, "ready", return_value=True):
            render = remotion_pieces.step_for(step)
            props = render.args["props"]
            self.assertEqual(props["rows"], "Clients")
            self.assertEqual((props["notes"], props["badges"]), ("", ""), "never 'Needs video edits'")
            empty = Step("graphic.insert_ui_moment", {"moment": "link_rows", "start_ms": 0, "params": {}}, "x", 0.8)
            self.assertIsNone(remotion_pieces.step_for(empty), "no rows said: never Ali, Sara, Usman")


if __name__ == "__main__":
    unittest.main()
