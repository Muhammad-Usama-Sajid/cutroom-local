"""Placing the story animation (story.apply, decision 84) and the design flow around it: the Editor puts the
rendered clips and the score on the timeline in one undo step; the design lists the Style Library's styles and names
a story; the runtime leaves out the ready pieces under the story and falls back to them with a note when the story
fails."""

from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest import mock

import agent_runtime
from auto_plan import Step
import command_fixtures
import edit_design
import review_loop
import story_maker

CLIPS = [{"start_ms": 2000, "end_ms": 5000, "path": "C:/cutroom-fixture/story/beat-1.mp4", "has_alpha": False,
          "words": "three steps"},
         {"start_ms": 12000, "end_ms": 15000, "path": "C:/cutroom-fixture/story/beat-2.mov", "has_alpha": True,
          "words": "the first step"}]


def fixture():
    editor, refs = command_fixtures.basic()
    editor.set_source_transcript(refs["talk"], [[0, 30000, "words"]])
    from project import Editor
    return Editor(editor.project), refs


class ApplyStoryTest(unittest.TestCase):
    def test_clips_and_score_go_at_their_times_in_one_undo_step(self):
        editor, refs = fixture()
        before = len(editor.project.clips)
        placed = editor.apply_story("Warm Canvas", CLIPS, score="C:/cutroom-fixture/story/score.wav",
                                    score_ms=20000)
        project = editor.project
        clips = [project.clip(clip_id) for clip_id in placed["clip_ids"]]
        self.assertEqual([(clip.start_ms, clip.end_ms) for clip in clips], [(2000, 5000), (12000, 15000)])
        self.assertEqual([clip.label for clip in clips],
                         ["Story: Warm Canvas - three steps", "Story: Warm Canvas - the first step"])
        self.assertTrue(all(clip.sound is False for clip in clips))
        track = next(item for item in project.tracks if item.id == placed["track_id"])
        videos = [item.id for item in project.tracks if item.kind == "Video"]
        self.assertEqual((track.name, videos[-1]), ("Story", track.id))  # Over every picture
        sound = next(item for item in project.tracks if item.id == placed["sound_track_id"])
        self.assertEqual((sound.name, sound.gain_db), ("Story sound", -16.0))
        self.assertEqual((sound.duck_under, sound.duck_ratio), ("v1", 6.0))  # Ducked under his voice
        score = [project.clip(clip_id) for clip_id in placed["score_clip_ids"]]
        self.assertEqual([(clip.start_ms, clip.end_ms) for clip in score], [(0, 20000)])
        editor.undo()
        self.assertEqual(len(editor.project.clips), before)
        self.assertFalse(any(item.name.startswith("Story") for item in editor.project.tracks))

    def test_a_look_change_on_a_clip_hidden_under_an_opaque_story_is_refused(self):
        # Proof run 7 (4 Dec 2026, IMG_0012): the review changed the classroom's colour 3 times under the opaque
        # Warm Canvas page, which draws the footage itself - nothing changed on screen.
        editor, refs = fixture()
        talk = editor.project.clip(refs["v1a"])
        whole = [{"start_ms": talk.start_ms, "end_ms": talk.end_ms, "path": "C:/cutroom-fixture/story/s.mp4",
                  "has_alpha": False, "words": ""}]
        colour = Step("effect.apply_preset", {"clip_id": talk.id, "kind": "color", "params": {"exposure": -0.3}},
                      "darker", 0.8)
        sound = Step("audio.clip", {"clip_id": talk.id, "fade_out_ms": 100}, "soft end", 0.8)
        self.assertFalse(agent_runtime.hidden_by_story(editor.project, colour), "no story yet")
        from project import Editor
        part = Editor(editor.project)  # The constructor makes its own copy.
        part.apply_story("Warm Canvas", [dict(whole[0], end_ms=talk.start_ms + 1000)])
        self.assertFalse(agent_runtime.hidden_by_story(part.project, colour), "covered only in part: it shows")
        clear = Editor(editor.project)
        clear.apply_story("Warm Canvas", [dict(whole[0], path="C:/cutroom-fixture/story/s.mov", has_alpha=True)])
        self.assertFalse(agent_runtime.hidden_by_story(clear.project, colour), "a transparent page lies over it")
        editor.apply_story("Warm Canvas", whole)
        self.assertTrue(agent_runtime.hidden_by_story(editor.project, colour))
        self.assertFalse(agent_runtime.hidden_by_story(editor.project, sound), "its sound is still heard")
        ctx = agent_runtime.Context()
        agent_runtime.validate_steps(editor.project, [colour], ctx,
                                     agent_runtime._check_context(editor.project, ctx))
        self.assertEqual(colour.error, agent_runtime.STORY_HIDES)

    def test_story_clips_dissolve_so_their_edges_are_no_hard_cuts(self):
        # IMG_7232 (21 Nov 2026): story.apply was refused - captions ended 0.16 s after a story clip's hard cut.
        import rules_engine
        editor, _refs = fixture()
        placed = editor.apply_story("Warm Canvas", CLIPS)
        fade = editor.project.clip(placed["clip_ids"][0]).effects[0]
        self.assertEqual((fade.kind, fade.params["in_ms"], fade.params["out_ms"], fade.params["end_ms"]),
                         ("fade", 200, 200, 3000))
        cuts = rules_engine._cuts(editor.project)
        self.assertFalse({2000, 5000, 12000, 15000} & set(cuts))

    def test_the_story_goes_below_the_captions(self):
        editor, _refs = fixture()
        captions = editor.add_track("Video")
        editor.rename_track(captions, "Captions")
        placed = editor.apply_story("Warm Canvas", CLIPS[:1])
        names = [item.name for item in editor.project.tracks if item.kind == "Video"]
        self.assertEqual(names[-2:], ["Story", "Captions"])
        self.assertEqual(placed["score_clip_ids"], [])

    def test_full_screen_beats_go_over_the_captions(self):
        # IMG_7232 (21 Nov 2026): white captions lay over the pale Isotype beats; the beat shows the words itself.
        editor, _refs = fixture()
        captions = editor.add_track("Video")
        editor.rename_track(captions, "Captions")
        editor.apply_story("Isotype", CLIPS[:1], over_captions=True)
        names = [item.name for item in editor.project.tracks if item.kind == "Video"]
        self.assertEqual(names[-2:], ["Captions", "Story"])

    def test_only_opaque_full_screen_beats_ask_to_go_over_the_captions(self):
        opaque = story_maker.Story("isotype", "Isotype", clips=[dict(CLIPS[0])])
        self.assertTrue(opaque.args()["over_captions"])
        self.assertFalse(story_maker.Story("isotype", "Isotype", clips=[dict(CLIPS[1])]).args()["over_captions"])
        footage = story_maker.Story("podcast-clip", "Podcast Clip", clips=[dict(CLIPS[0])], full=True)
        self.assertFalse(footage.args()["over_captions"])

    def test_a_clip_over_recitation_is_refused(self):
        editor, refs = fixture()
        editor.set_source_protected_ranges(refs["talk"], [[3000, 4000]])
        with self.assertRaises(ValueError) as caught:
            editor.apply_story("Warm Canvas", CLIPS)
        self.assertIn("protected part", str(caught.exception))

    def test_an_islamic_video_has_no_score_over_recitation(self):
        editor, refs = fixture()
        editor.set_source_protected_ranges(refs["talk"], [[6000, 9000]])
        placed = editor.apply_story("Warm Canvas", CLIPS, score="C:/cutroom-fixture/story/score.wav",
                                    score_ms=20000, islamic=True)
        score = [editor.project.clip(clip_id) for clip_id in placed["score_clip_ids"]]
        self.assertEqual([(clip.start_ms, clip.end_ms, clip.in_ms) for clip in score],
                         [(0, 6000, 0), (9000, 20000, 9000)])

    def test_bad_clips_are_refused(self):
        editor, _refs = fixture()
        for clips in ([], [{"start_ms": 5000, "end_ms": 4000, "path": "x.mp4"}],
                      [{"start_ms": 0, "end_ms": 4000, "path": "a.mp4"}, {"start_ms": 3000, "end_ms": 6000,
                                                                          "path": "b.mp4"}]):
            with self.assertRaises(ValueError):
                editor.apply_story("Warm Canvas", clips)

    def test_the_command_is_kept_from_free_model_plans(self):
        import auto_plan
        import command_catalog
        import command_layer
        command_catalog.install_commands()
        self.assertEqual(command_layer.get("story.apply").method, "apply_story")
        self.assertIn("story.apply", auto_plan.NOT_FOR_MODELS)


def story(captions_off=False):
    return story_maker.Story("warm-canvas", "Warm Canvas", clips=[dict(CLIPS[0])], score="s.wav", score_ms=20000,
                             captions_off=captions_off)


class StoryStepsTest(unittest.TestCase):
    def test_pieces_under_the_story_are_left_out_and_story_apply_comes_last(self):
        under = Step("engine.render_layer", {"start_ms": 3000, "composition": "X"}, "a piece", 0.8)
        later = Step("engine.render_layer", {"start_ms": 8000, "composition": "Y"}, "a piece", 0.8)
        captions = Step("captions.insert_template", {"payload": {}, "cues": []}, "captions", 0.8)
        steps = agent_runtime.story_steps([under, later, captions], story(), islamic=False)
        self.assertEqual(under.error, agent_runtime.STORY_DROPPED)
        self.assertEqual((later.error, captions.error), ("", ""))
        self.assertEqual(steps[-1].cmd, "story.apply")
        self.assertEqual(steps[-1].args["clips"], [CLIPS[0]])

    def test_a_caption_style_leaves_out_cutroom_captions(self):
        captions = Step("captions.insert_template", {"payload": {}, "cues": []}, "captions", 0.8)
        style = Step("captions.apply_style", {"style": "x"}, "style", 0.8)
        agent_runtime.story_steps([captions, style], story(captions_off=True), islamic=True)
        self.assertEqual((captions.error, style.error), (agent_runtime.STORY_CAPTIONS,) * 2)

    def test_beats_move_to_where_their_words_are_said_after_the_cut(self):
        words = [(0.0, 0.5, "Today"), (0.5, 1.0, "three"), (1.0, 1.6, "steps"), (4.0, 4.5, "first")]
        beats = agent_runtime.story_beats([{"start": 9.0, "end": 11.0, "words": "three steps", "what": "a list"},
                                           {"start": 20.0, "end": 22.0, "words": "not said", "what": ""}],
                                          words, removed=[(2000, 12000)])
        self.assertEqual([(beat.start, beat.end, beat.what) for beat in beats],
                         [(0.5, 1.9, "a list"), (10.0, 12.0, "")])

    def test_a_beat_spelled_a_little_differently_still_finds_its_words(self):
        # IMG_7232 (21 Nov 2026): the design wrote "روبوٹس", the transcript heard "بورٹس"; the beat went 7 s late.
        words = [(0.0, 0.5, "آج"), (28.46, 28.8, "سیون"), (28.8, 29.1, "بلین"), (29.1, 29.3, "کے"),
                 (29.3, 29.6, "نائن"), (29.6, 29.9, "بلین"), (29.9, 30.23, "بورٹس"), (36.0, 36.5, "آخر")]
        beats = agent_runtime.story_beats([{"start": 39.0, "end": 43.0, "words": "سیون بلین کے نائن بلین روبوٹس",
                                            "what": ""}], words, removed=[(1000, 4000)])
        self.assertEqual([(beat.start, beat.end) for beat in beats], [(28.46, 30.53)])

    def test_a_failed_story_keeps_the_pieces_with_a_plain_note(self):
        piece = Step("engine.render_layer", {"start_ms": 3000, "composition": "X"}, "a piece", 0.8)
        compiled = SimpleNamespace(notes=[])
        design = SimpleNamespace(story={"style": "warm-canvas", "beats": []})
        heard = []
        with mock.patch.object(agent_runtime, "make_story", side_effect=story_maker.StoryError("no page")):
            steps, result, judged, used = agent_runtime._with_story(
                None, None, [piece], "result", {}, None, {}, design, compiled, None, None, {}, islamic=False,
                progress=heard.append)
        self.assertEqual((steps, result, judged), ([piece], "result", {}))
        self.assertEqual(piece.error, "")
        self.assertIn("could not be made (no page); the ready pieces were used", compiled.notes[0])
        self.assertEqual(heard, compiled.notes)
        self.assertEqual(used, {"failed": "no page", "style": "warm-canvas"})

    def test_a_made_story_is_placed_and_checked(self):
        piece = Step("engine.render_layer", {"start_ms": 3000, "composition": "X"}, "a piece", 0.8)
        compiled = SimpleNamespace(notes=[])
        design = SimpleNamespace(story={"style": "warm-canvas", "beats": []})
        with mock.patch.object(agent_runtime, "make_story", return_value=story()), \
                mock.patch.object(agent_runtime, "validate_steps", return_value=("checked", {})) as checked:
            steps, result, _judged, used = agent_runtime._with_story(
                None, "base", [piece], "result", {}, None, {}, design, compiled, None, None, {}, islamic=False)
        self.assertEqual([step.cmd for step in steps], ["engine.render_layer", "story.apply"])
        self.assertEqual(result, "checked")
        checked.assert_called_once()
        self.assertTrue(used["placed"])
        self.assertEqual(used["style"], "Warm Canvas")


class DesignStoryTest(unittest.TestCase):
    def test_the_design_request_lists_the_styles_and_its_schema_names_a_story(self):
        brief = SimpleNamespace(text=lambda: "THE VIDEO", kind="talk")
        instruction = SimpleNamespace(text="make it nice")
        text = edit_design.request(instruction, brief, stories="warm-canvas | Explainer | 9:16 | full screen")
        self.assertIn("THE STORY", text)
        self.assertIn("warm-canvas | Explainer", text)
        self.assertNotIn("THE STORY", edit_design.request(instruction, brief))
        shape = edit_design.schema(stories=["warm-canvas"])
        self.assertIn("story", shape["required"])
        self.assertEqual(shape["properties"]["story"]["properties"]["style"]["enum"], ["", "warm-canvas"])
        self.assertNotIn("story", edit_design.schema()["properties"])

    def test_the_story_is_read_with_its_beats_in_seconds(self):
        found = edit_design.read_story({"style": "warm-canvas", "beats": [
            {"start": "0:12.5", "end": "0:16", "words": "three  steps", "what": "a list"},
            {"start": "0:20", "end": "0:19", "words": "backwards", "what": ""},
            {"start": "soon", "end": "0:30", "words": "no time", "what": ""}]})
        self.assertEqual(found, {"style": "warm-canvas", "beats": [{"start": 12.5, "end": 16.0,
                                                                     "words": "three steps", "what": "a list"}]})
        self.assertEqual(edit_design.read_story({"style": "", "beats": []}), {})
        self.assertEqual(edit_design.read_story({"style": "other", "beats": []}, ["warm-canvas"]), {})

    def test_the_design_asks_with_the_menu_and_drops_an_unknown_style(self):
        brief = SimpleNamespace(text=lambda: "THE VIDEO", kind="talk")
        instruction = SimpleNamespace(text="make it nice")
        answer = {"explain": "e", "style": "talking_head", "graphics": "light", "energy": "", "mood": "",
                  "captions": True, "colour": True, "voice_clean": True, "transitions": False, "animations": [],
                  "title": "", "motion_look": "", "story": {"style": "warm-canvas", "beats": []}}
        import auto_plan
        import edit_brief
        with mock.patch.object(edit_brief, "STYLE_IDS", ("talking_head",)), \
                mock.patch.object(auto_plan, "ask", return_value=answer) as asked:
            design = edit_design.ask(object(), instruction, brief, stories=("MENU LINE", ["warm-canvas"]))
            self.assertIn("MENU LINE", asked.call_args.args[2])
            self.assertEqual(design.story, {"style": "warm-canvas", "beats": []})
            design = edit_design.ask(object(), instruction, brief, stories=("MENU LINE", ["karaoke-subs"]))
            self.assertEqual(design.story, {})

    def test_a_tall_video_is_offered_only_tall_styles(self):
        import style_library
        tall = SimpleNamespace(key="48-punch", width=720, height=1280)
        wide = SimpleNamespace(key="01-wide", width=1280, height=720)
        with mock.patch.object(style_library, "load_styles", return_value=[tall, wide]), \
                mock.patch.object(style_library, "menu_lines", side_effect=lambda cards: [c.key for c in cards]):
            self.assertEqual(edit_design.story_menu(tall=True), ("48-punch", ["48-punch"]))
            self.assertEqual(edit_design.story_menu(tall=False), ("01-wide", ["01-wide"]))
            self.assertEqual(edit_design.story_menu()[1], ["48-punch", "01-wide"])

    def test_the_menu_is_only_for_claude_code(self):
        self.assertEqual(agent_runtime.story_menu(SimpleNamespace(id="ollama")), ("", []))

    def test_a_video_with_no_talk_gets_no_story_menu(self):
        # Proof run 7 (4 Dec 2026, IMG_0012, a classroom pan with no talk): a story drawn over the whole video shrank
        # the footage to a small card for half of it and left out the design's title and labels.
        import edit_design
        claude = SimpleNamespace(id="claude_cli")
        with mock.patch.object(edit_design, "story_menu", return_value=("MENU", ["warm-canvas"])):
            self.assertEqual(agent_runtime.story_menu(claude, talk=True), ("MENU", ["warm-canvas"]))
            self.assertEqual(agent_runtime.story_menu(claude, talk=False), ("", []))

    def test_the_story_idea_is_the_design_s_title_and_plan(self):
        design = SimpleNamespace(title="Reading Time", explain="A slow pan  around a classroom.")
        self.assertEqual(agent_runtime.story_idea(design), 'Its title: "Reading Time". A slow pan around a classroom.')
        self.assertEqual(agent_runtime.story_idea(SimpleNamespace(title="", explain="")), "")


class WhatViduUsedTest(unittest.TestCase):
    def test_the_style_each_beat_the_rounds_and_tokens_are_named(self):
        used = story().used()
        used.update(fix_rounds=1, tokens={"input": 1000, "output": 500},
                    beats=[{"start": 2.0, "end": 5.0, "words": "three steps", "what": ""}])
        lines = review_loop.story_lines(used)
        self.assertEqual(lines[0], "- Story animation: the style Warm Canvas, 1 fix round(s), 1500 tokens.")
        self.assertEqual(lines[1], "  2.0-5.0 s: \"three steps\"")
        self.assertIn("not made (no page)", review_loop.story_lines({"failed": "no page"})[0])
        self.assertEqual(review_loop.story_lines(None), [])


if __name__ == "__main__":
    unittest.main()
