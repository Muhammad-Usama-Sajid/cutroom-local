"""No silent skipping (the owner's review of the overnight edits, 18 Nov 2026): one bad part never takes a whole
step with it. Three edits lost every caption for 1-7 lines read at 16-17 characters a second against his limit of
15; one cut range beside a word took every repeat cut with it; punch-ins were refused whole for a key on a verse
the design itself had found; a B-roll step named the catalog's example clip "@v1a"; and the notes still said
"40 caption(s) made"."""
import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime  # noqa: E402
import edit_brief  # noqa: E402
import edit_compile  # noqa: E402
import rules_engine  # noqa: E402
from agent_runtime import Context  # noqa: E402
from auto_plan import Step  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from project import Editor, Project, Source  # noqa: E402
from tests.test_edit_brain import talk_project  # noqa: E402

LONG_LINE = "we have to think about where we are heading now"  # 47 characters.


def rule(check: str, **action):
    """An active starter rule of ``check`` the owner edited (version 2: his own limits count)."""
    starter = next(item for item in rules_engine.STARTER if item["action"].get("check") == check)
    made = rules_engine.Rule.from_dict(starter)
    made.action = {**made.action, **action}
    made.version = 2
    return made


def words_of(cues) -> list[str]:
    return " ".join(cue[2] for cue in cues).split()


class CaptionTimingTests(unittest.TestCase):
    def test_a_line_too_fast_to_fix_is_kept_with_every_word(self):
        cues = [[0, 900, LONG_LINE], [900, 4000, "and what comes next"]]
        kept = edit_compile._readable_cues(cues, 32, 15.0)
        self.assertEqual(words_of(kept), words_of(cues), "No spoken word is left out")
        self.assertGreater(kept[0][1] - kept[0][0], 900, "It took the time the next caption could spare")
        self.assertLessEqual(kept[1][0] - 900, edit_compile.CAPTION_LAG_MS, kept)
        self.assertLessEqual(kept[0][1], kept[1][0], "Never two captions at once")

    def test_the_rule_limit_decides_how_long_a_line_shows(self):
        cues = [[0, 2000, "thirty characters in this one"], [6000, 8000, "later"]]
        at_18 = edit_compile._readable_cues(cues, 32, 18.0)
        at_12 = edit_compile._readable_cues(cues, 32, 12.0)
        self.assertEqual(at_18[0][1], 2000, at_18)
        need = edit_compile.caption_need_ms(cues[0][2], 12.0)
        self.assertEqual(at_12[0][1] - at_12[0][0], need, at_12)
        self.assertEqual(words_of(at_12), words_of(cues))

    def test_a_line_shortened_at_a_cut_keeps_its_words(self):
        project = Project.new("Cut")
        cues = [[0, 3000, "one two"], [3000, 3480, "three"]]
        kept = edit_compile._clear_of_cuts(project, cues, [(3500, 4000)], 0)
        self.assertEqual(words_of(kept), ["one", "two", "three"], kept)

    def test_the_compiler_aims_under_the_owners_limit(self):
        self.assertEqual(agent_runtime._caption_cps([rule("caption_reading_speed", max_cps=15.0)]), 14.7)
        starter = rules_engine.Rule.from_dict(next(item for item in rules_engine.STARTER
                                                   if item["action"].get("check") == "caption_reading_speed"))
        self.assertEqual(agent_runtime._caption_cps([starter]), 0.0, "Never edited: the built-in limits")


def caption_editor():
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    source = Source("src-talk", "talk.mp4", "talk.mp4", "Video", 20000, True, True, 1080, 1920, 30.0)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=20000)
    return editor


class CaptionStepTests(unittest.TestCase):
    def check(self, editor, steps, rules):
        ctx = Context(rules=rules, placeholders={}, known=None)
        return agent_runtime.validate_steps(editor.project, steps, ctx,
                                            agent_runtime._check_context(editor.project, ctx, "captions"))

    def test_a_caption_step_with_a_few_fast_lines_is_kept_and_reported(self):
        editor = caption_editor()
        payload = edit_compile.caption_payload(editor.project, "shorts", None)
        cues = [[0, 2000, "first words here"], [2000, 3000, "these words go fast"], [3000, 6000, "and slow"]]
        step = Step("captions.insert_template", {"payload": payload, "cues": cues}, "Captions.", 0.8)
        result, _judged = self.check(editor, [step], [rule("caption_reading_speed", max_cps=15.0)])
        self.assertEqual(step.error, "", step.error)
        self.assertEqual(sum(1 for track in result.tracks if track.name.startswith("Caption")), 1)
        notes = agent_runtime.lost_notes([step])
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("0:02.0", notes[0])
        self.assertIn("leaving them out would lose spoken words", notes[0])

    def test_fast_lines_and_captions_near_a_cut_together_keep_the_captions(self):
        # Proof run 8 (4 Dec 2026, IMG_7188): 5 fast lines and 2 captions ending a frame from a cut - each kind
        # alone was kept, the two together refused the step and the video had NO captions.
        rules = [rule("caption_reading_speed", max_cps=17.0), rule("caption_cut_gap")]
        rules[0].id, rules[1].id = "r-speed", "r-gap"
        found = [rules_engine.Finding("r-speed", "speed:a", "Too fast.", 34200),
                 rules_engine.Finding("r-gap", "gap:c:34880", "Near a cut.", 34900)]
        step = Step("captions.insert_template", {"cues": []})
        note = agent_runtime._caption_timing(step, found, rules)
        self.assertIn("1 caption line(s) stay faster", note)
        self.assertIn("1 caption(s) end a frame or two from a cut (0:34.9)", note)
        self.assertIn("they stay", agent_runtime._caption_timing(step, found[1:], rules))
        rules.append(rule("caption_lines"))
        rules[2].id = "r-lines"
        found.append(rules_engine.Finding("r-lines", "lines:x", "Too long.", 0))
        self.assertEqual(agent_runtime._caption_timing(step, found, rules), "", "another rule still refuses it")

    def test_other_rules_still_refuse_a_caption_step(self):
        found = [rules_engine.Finding("r-lines", "lines:x", "Too long.", 0)]
        rules = [rule("caption_lines")]
        rules[0].id = "r-lines"
        step = Step("captions.insert_template", {"cues": []})
        self.assertEqual(agent_runtime._caption_timing(step, found, rules), "")


def word_editor():
    """A talk whose words touch except one pause of 1 s (2.0-3.0 s)."""
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    words = [[0, 1000, "a"], [1000, 2000, "b"], [3000, 4000, "c"], [4000, 5000, "d"], [5000, 6000, "e"]]
    source = Source("src-talk", "talk.mp4", "talk.mp4", "Video", 6000, True, True, 1080, 1920, 30.0,
                    transcript=[[0, 6000, "a b c d e"]], transcript_words=words)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=6000)
    return editor


class RefusedCutTests(unittest.TestCase):
    def test_only_the_refused_range_of_a_cut_is_left_out(self):
        editor = word_editor()
        ctx = Context(rules=[rule("cut_inside_word")], placeholders={}, known=None)
        check_ctx = agent_runtime._check_context(editor.project, ctx, "cut")
        steps = [Step("timeline.extract_many", {"ranges": [[2200, 2800], [4400, 4600]]}, "Cuts.", 0.7)]
        agent_runtime.validate_steps(editor.project, steps, ctx, check_ctx)
        self.assertTrue(steps[0].error, "Together the step breaks the cut rule")
        self.assertEqual(agent_runtime._refused_ranges(editor.project, steps, ctx, check_ctx), [(4400, 4600)])

    def test_a_later_cut_step_is_judged_on_the_original_timeline(self):
        editor = word_editor()
        ctx = Context(rules=[rule("cut_inside_word")], placeholders={}, known=None)
        check_ctx = agent_runtime._check_context(editor.project, ctx, "cut")
        steps = [Step("timeline.extract_many", {"ranges": [[2200, 2800]]}, "Pause.", 0.7),
                 Step("timeline.extract_many", {"ranges": [[3800, 4000]]}, "Inside c (4.4-4.6 s before).", 0.7)]
        agent_runtime.validate_steps(editor.project, steps, ctx, check_ctx)
        self.assertEqual(steps[0].error, "")
        self.assertTrue(steps[1].error)
        self.assertEqual(agent_runtime._refused_ranges(editor.project, steps, ctx, check_ctx), [(4400, 4600)])

    def test_the_compiler_leaves_out_only_the_skipped_cut(self):
        editor = talk_project()
        brief = edit_brief.build_brief(editor.project, parse_instruction("cut the pauses, captions"))
        playbook = edit_compile.load_playbook(brief.style)
        choices = edit_compile.default_choices(brief, playbook)
        whole = edit_compile.compile_plan(editor.project, brief, playbook, choices).removed
        self.assertIn((39650, 42850), whole)
        less = edit_compile.compile_plan(editor.project, brief, playbook, choices, skip=[(39700, 39800)]).removed
        self.assertEqual(less, [item for item in whole if item != (39650, 42850)])


class DesignStepTests(unittest.TestCase):
    def test_the_designs_verse_is_protected_before_the_compile(self):
        editor = talk_project(protected=None)
        clip = editor.project.clips[0]
        brief = edit_brief.build_brief(editor.project, parse_instruction("captions"))
        found = [Step("quran.captions", {"clip_id": clip.id, "matches": [
            {"sura": 94, "first": 5, "last": 5, "start_ms": 23600, "end_ms": 27000, "certain": False}]})]
        with mock.patch.object(agent_runtime, "_design_tools", return_value=found):
            protected = agent_runtime._with_design_verses(editor.project, brief, object()).protected
        self.assertIn((23600, 27000), [(low, high) for low, high, *_rest in protected])

    def test_the_catalogs_example_clip_id_becomes_the_talk_clip(self):
        editor = talk_project()
        steps = agent_runtime._real_clip_ids([Step("broll.propose", {"clip_id": "@v1a", "limit": 4})],
                                             editor.project)
        self.assertEqual(steps[0].args["clip_id"], editor.project.clips[0].id)

    def test_a_background_blur_uses_the_speakers_person_mask(self):
        record = {"key": "340695d945922e17f53f54b5", "in_ms": 0, "duration_ms": 6000, "rate": "30", "width": 360, "height": 640}
        steps = [Step("mask.object", {"clip_id": "c1", "effect": "subject", "time_ms": 2000, "x": 0.5, "y": 0.45}),
                 Step("mask.object", {"clip_id": "c1", "effect": "blur_object", "time_ms": 0, "x": 0.2, "y": 0.2})]
        made = agent_runtime._person_masks(steps, record)
        self.assertEqual((made[0].cmd, made[0].args), ("clip.isolate_subject", {"clip_id": "c1", "record": record}))
        self.assertEqual(made[1].cmd, "mask.object", "A blurred object (a face, a plate) keeps its object mask")
        same = agent_runtime._person_masks([Step("mask.object", {"clip_id": "c1", "effect": "subject"})], {})
        self.assertEqual(same[0].cmd, "mask.object", "No person mask: nothing to swap")

    def test_the_person_mask_command_blurs_around_the_speaker(self):
        editor = word_editor()
        clip = editor.project.clips[0]
        record = {"key": "340695d945922e17f53f54b5", "in_ms": 0, "duration_ms": 6000, "rate": "30", "width": 360, "height": 640}
        step = agent_runtime._person_masks([Step("mask.object", {"clip_id": clip.id, "effect": "subject"})],
                                           record)[0]
        ctx = Context(rules=[], placeholders={}, known=None)
        result, _judged = agent_runtime.validate_steps(editor.project, [step], ctx,
                                                       agent_runtime._check_context(editor.project, ctx, "cut"))
        self.assertEqual(step.error, "")
        effect = next(effect for effect in result.clip(clip.id).effects if effect.kind == "subject")
        self.assertEqual((effect.params.get("background", "keep"), result.clip(clip.id).subject_mask["key"]),
                         ("keep", "340695d945922e17f53f54b5"))
        self.assertGreater(float(effect.params.get("background_blur", 14.0)), 0)

    def test_a_graphic_that_calls_its_own_words_a_verse_is_refused(self):
        made_up = Step("engine.render_layer", {"composition": "vidu-made/QuranAyahWordBuild", "engine": "remotion",
                                               "props": {"kicker": "قرآن پاک کی آیت", "line": "ہر مشکل کے بعد آسانی"},
                                               "start_ms": 2655})
        name_tag = Step("engine.render_layer", {"composition": "vidu-made/ProphetNameTagSabr", "engine": "remotion",
                                                "props": {"name": "حضرت ایوب علیہ السلام", "pill": "صبر"},
                                                "start_ms": 5000})
        english = Step("graphic.add", {"text": "A VERSE ABOUT PATIENCE"})
        spoken = Step("captions.insert_template", {"cues": [[0, 2000, "قرآن میں اللہ فرماتا ہے"]]})
        self.assertEqual(agent_runtime.verse_claim(made_up), "قرآن")
        self.assertEqual(agent_runtime.verse_claim(english).casefold(), "verse")
        self.assertEqual((agent_runtime.verse_claim(name_tag), agent_runtime.verse_claim(spoken)), ("", ""))
        editor = word_editor()
        ctx = Context(rules=[], placeholders={}, known=None)
        agent_runtime.validate_steps(editor.project, [made_up], ctx,
                                     agent_runtime._check_context(editor.project, ctx, "cut"))
        self.assertIn("not the verified verse", made_up.error)
        self.assertTrue(agent_runtime.lost_notes([made_up])[0].startswith("Not done: an animation"))

    def test_every_step_left_out_is_said_in_plain_words(self):
        steps = [Step("captions.insert_template", {}, error="breaks the rule 'Caption reading speed': ..."),
                 Step("engine.render_layer", {}, error="Left out by Vidu's self-check (it looked at the frames)."),
                 Step("effect.color_match", {})]
        notes = agent_runtime.lost_notes(steps)
        self.assertEqual(notes, ["Not done: the captions - breaks the rule 'Caption reading speed': ..."])


if __name__ == "__main__":
    unittest.main()
