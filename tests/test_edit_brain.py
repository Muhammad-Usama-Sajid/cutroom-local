"""The edit brain's decision part (the owner's request 103 of 15 November 2026: "we do not understand the sense of
editing"; task BRAIN).

Before it, Complete Edit had a fixed goal list and Polish placed its graphics on an even grid over the whole video.
Now:
1. the owner's own words in the start question ("edit with motion graphics, warm, for Shorts", Urdu or English) are
   read by rules first, the model only for words no rule reads, and said back in one plain sentence;
2. an edit brief (kind, platform, message, feeling, key moments with IDs, hooks, protected ranges, a style) is made
   from what Cutroom measured, with no model;
3. playbooks (data files) hold each style's moves, budgets, timings and rules-only defaults; the model answers short
   closed questions with offered IDs only; the compiler turns the moves into Cutroom's commands - anchored to the
   key moments, one graphic at a time, within the budget, never on a protected range;
4. Complete Edit's start question carries the words, and Polish plans through the brief and a playbook.
No network: the models are stand-ins.
"""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import agent_runtime
import auto_edit_ui
import auto_plan
import edit_brief
import edit_compile
import polish_recipe
from agent_runtime import Context
from edit_brief import Instruction, parse_instruction
from project import Editor, Project, Source


def picture_project(width=1080, height=1920, duration=21000):
    editor = Editor(Project.new("Family"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    source = Source(uuid.uuid4().hex, "family.mp4", "family.mp4", "Video", duration, True, False, width, height,
                    30.0)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration)
    return editor


TALK = ["Do you know how many years he was ill?", "He was ill for eighteen years.", "But he never complained.",
        "He kept his patience every single day.", "Allah tested him with his family and his home.",
        "", "", "His wealth was gone, his children were gone.", "Yet his heart was full of gratitude.",
        "That is the lesson of patience for us.", "Remember it in your own hardship.", "May we learn from it."]


def talk_project(protected=(20000, 28000), gap_at=40000):
    """A 60 s vertical talk: a sentence every 4 s (none from 20 to 28 s: a protected recitation there), and a long
    pause of 3 s before ``gap_at``."""
    editor = Editor(Project.new("Bayan"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    cues, words, at = [], [], 0
    for text in TALK:
        if text:
            cues.append([at, at + 3500, text])
            words.append([at, at + 3500, text.split()[0]])
        at += 4000 if at + 4000 != gap_at else 7000
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 60000, True, True, 1080, 1920, 30.0,
                    transcript=cues, transcript_words=words, protected_ranges=[list(protected)] if protected else [])
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=60000)
    return editor


class Model:
    id, model = "scripted", "test"

    def __init__(self, *answers, fail=False):
        self.answers, self.fail = list(answers), fail
        self.prompts, self.schemas, self.systems, self.last_usage = [], [], [], None

    supports_images = False

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        self.systems.append(system)
        self.prompts.append(prompt)
        self.schemas.append(schema)
        if self.fail:
            raise RuntimeError("the server is not there")
        return self.answers.pop(0) if self.answers else {}


def children_colours(project) -> set:
    from composition_data import checked_project
    colours = set()
    for clip in project.clips:
        graphic = getattr(project.source(clip.source_id), "graphic", None)
        if graphic is None or graphic.kind != "composition":
            continue
        for source in checked_project(graphic.composition).sources:
            colours.update(value.lower() for value in (source.graphic.color, source.graphic.gradient_color) if value)
    return colours


class InstructionTests(unittest.TestCase):
    def test_english_words_become_a_goal_and_modifiers(self):
        found = parse_instruction("Edit it with motion graphics, warm, for YouTube Shorts, about 45 seconds")
        self.assertEqual((found.style, found.graphics, found.mood, found.platform, found.length_s),
                         ("motion_graphics", "heavy", "warm", "shorts", 45.0))
        self.assertEqual(found.unread, [])
        self.assertEqual(edit_brief.describe(found), "Cutroom will make a Motion-Graphics Edit for Shorts (vertical): "
                                                     "warm, many motion graphics, about 45 s.")

    def test_urdu_and_roman_urdu_words_are_read_too(self):
        found = parse_instruction("موشن گرافکس کے ساتھ ایڈٹ کریں، شارٹس کے لیے ۳۰ سیکنڈ، پرسکون")
        self.assertEqual((found.style, found.platform, found.length_s, found.energy),
                         ("motion_graphics", "shorts", 30.0, "calm"))
        self.assertEqual(found.unread, [], "Urdu filler words and punctuation are not sent to the model")
        roman = parse_instruction("family video ko pyar se edit karo, captions bhi")
        self.assertEqual((roman.kind, roman.mood, roman.goal), ("family_moment", "warm", "captions"))
        self.assertEqual(parse_instruction("").text, "")
        self.assertEqual(edit_brief.describe(parse_instruction("")), "")

    def test_making_a_short_wins_over_captions(self):
        """Architecture audit (17 Nov 2026): "make a short with captions" was read as captions on the whole video."""
        for words in ("make a short with captions", "make me a reel with subtitles", "60 sec short with captions",
                      "short banao captions ke saath", "turn it into a short with captions",
                      "Edit this video into a professional one-minute short with motion graphics and captions",
                      "isko short mein convert karo, captions bhi"):
            self.assertEqual(parse_instruction(words).goal, "daily_short", words)
        for words in ("add captions to this short", "captions only"):
            self.assertEqual(parse_instruction(words).goal, "captions", words)

    def test_lengths_said_with_a_hyphen_or_in_words(self):
        """Architecture audit (17 Nov 2026): "one-minute", "3-minute" and "60-second" gave no length."""
        for words, seconds in (("make a one-minute short", 60), ("make a 3-minute video", 180),
                               ("60-second reel", 60), ("half a minute short", 30), ("forty five seconds", 45),
                               ("one and a half minutes", 90), ("sixteen seconds", 16), ("ek minute ki short", 60)):
            found = parse_instruction(words)
            self.assertEqual(found.length_s, seconds, words)
            self.assertEqual(found.unread, [], words)
        ceiling = parse_instruction("under a minute short")
        self.assertEqual((ceiling.length_s, ceiling.length_max, ceiling.unread), (60, True, []))
        for words in ("send a mp4", "a man talks"):
            self.assertEqual(parse_instruction(words).length_s, 0, words)

    def test_only_unread_words_go_to_the_model_and_the_rules_win(self):
        found = parse_instruction("for Shorts, make it zesty")
        self.assertEqual(found.unread, ["zesty"])
        self.assertTrue(edit_brief.needs_model(found))
        model = Model({"why": "zesty means lively", "goal": "", "style": "motion_graphics", "platform": "youtube_long",
                       "energy": "high", "mood": "sad", "graphics": "", "length_s": 0})
        merged = edit_brief.ask_instruction(model, found)
        self.assertEqual((merged.platform, merged.style, merged.energy, merged.mood),
                         ("shorts", "motion_graphics", "high", ""), "A rule's reading wins; 'sad' is not offered")
        self.assertEqual(sorted(merged.by_model), ["energy", "style"])
        self.assertEqual(model.schemas[0]["properties"]["energy"]["enum"], ["", "calm", "medium", "high"])
        self.assertIn('"zesty"', model.prompts[0])
        quiet = Model()
        edit_brief.ask_instruction(quiet, parse_instruction("motion graphics for Shorts"))
        self.assertEqual(quiet.prompts, [], "Nothing unread: no model call")
        self.assertEqual(edit_brief.ask_instruction(Model(fail=True), found).unread, ["zesty"])

    def test_the_words_choose_whether_complete_edit_uses_a_playbook(self):
        project = picture_project().project
        self.assertTrue(edit_brief.uses_playbook("polish", project, Instruction()))
        self.assertFalse(edit_brief.uses_playbook("clean_talk", project, Instruction()))
        self.assertTrue(edit_brief.uses_playbook("clean_talk", project, parse_instruction("with motion graphics")))
        self.assertTrue(edit_brief.uses_playbook("polish", project, parse_instruction("add captions")))
        self.assertTrue(edit_brief.uses_playbook("captions", project, Instruction()), "VALIDATE-M: through the brain")
        self.assertTrue(edit_brief.uses_playbook("clean_talk", project, parse_instruction("make a short")))
        self.assertTrue(edit_brief.uses_playbook("daily_short", project, Instruction()))
        self.assertFalse(edit_brief.uses_playbook("documentary", project, Instruction()))
        self.assertFalse(edit_brief.uses_playbook("polish", project, parse_instruction("documentary")))


class BriefTests(unittest.TestCase):
    def test_a_picture_video_brief(self):
        faces = {16000: [(300, 500, 300, 300)]}
        brief = edit_brief.build_brief(picture_project().project, parse_instruction("warm"), faces=faces)
        self.assertEqual((brief.kind, brief.platform, brief.style), ("family_moment", "shorts", "warm_family"))
        self.assertTrue(3 <= len(brief.key_moments) <= 7)
        self.assertEqual(brief.key_moments, sorted(brief.key_moments, key=lambda key: brief.moment(key).start_ms))
        self.assertTrue(brief.hook_candidates and brief.hook_candidates[0] == brief.moments[0].id)
        self.assertTrue(brief.moment(brief.hook_candidates[0]).faces, "The people's moment ranks first")
        self.assertEqual(brief.feeling, ["calm", "warm joy", "gratitude"])
        text = brief.text()
        self.assertIn("MOMENTS (best first; choose only these IDs):", text)
        self.assertIn("PROTECTED (never touched): none", text)
        self.assertEqual(edit_brief.build_brief(picture_project().project,
                                                parse_instruction("motion graphics")).style, "motion_graphics")

    def test_a_talk_brief_never_offers_a_protected_moment(self):
        brief = edit_brief.build_brief(talk_project().project, Instruction())
        self.assertEqual((brief.kind, brief.style), ("bayan_short", "reminder_short"))
        self.assertEqual([(start, end) for start, end, _what in brief.protected], [(20000, 28000)])
        for item in brief.moments:
            self.assertFalse(item.start_ms < 28000 and 20000 < item.end_ms, item)
        first = next(item for item in brief.moments if item.start_ms == 0)
        self.assertIn("a question", first.why)
        self.assertTrue(any("number" in item.why for item in brief.moments))

    def test_a_video_map_is_read_when_given(self):
        video_map = {"duration_ms": 21000, "talk_share": 0.0, "kind": "family_moment",
                     "moments": [{"id": "S7", "start_ms": 4000, "end_ms": 6000, "score": 90, "why": "a smile",
                                  "faces": True},
                                 {"id": "S2", "start_ms": 9000, "end_ms": 12000, "score": 40},
                                 {"id": "S9", "start_ms": 14000, "end_ms": 16000, "score": 70, "keywords": ["home"]}],
                     "protected": [(9500, 10000, "a dua")]}
        brief = edit_brief.build_brief(picture_project().project, Instruction(), video_map=video_map)
        self.assertEqual([item.id for item in brief.moments], ["S7", "S9"], "The map's IDs; never a protected one")
        self.assertEqual(brief.moment("S9").icons[:1], ["home"])
        self.assertIn((9500, 10000, "a dua"), brief.protected)


class PlaybookTests(unittest.TestCase):
    def test_the_five_playbooks_load(self):
        found = edit_compile.playbooks()
        self.assertLessEqual(set(edit_brief.STYLE_IDS), set(found), "The five shipped ones (and any taught style)")
        found = {key: value for key, value in found.items() if key in edit_brief.STYLE_IDS}
        for playbook in found.values():
            self.assertEqual(playbook["title"], edit_brief.STYLE_TITLES[playbook["id"]])
            self.assertTrue(playbook["beats"] and playbook["moves"])
            self.assertEqual(playbook["budgets"]["sound_accents_per_min"], 0, "No sound accents by default (Q175)")
        self.assertNotIn("punch_in", found["warm_family"]["moves"])
        self.assertEqual(found["motion_graphics"]["look"]["motion_look"], "clean_cards")

    def test_a_wrong_playbook_is_refused_in_plain_words(self):
        folder = Path(tempfile.mkdtemp(prefix="cutroom-playbooks-"))
        (folder / "odd.json").write_text(json.dumps({"format": "cutroom-playbook", "id": "odd", "title": "Odd",
                                                     "moves": ["spin_everything"], "budgets": {}}), encoding="utf-8")
        with self.assertRaisesRegex(edit_compile.PlaybookError, "moves Cutroom does not know: spin_everything"):
            edit_compile.load_playbook("odd", folder)
        with self.assertRaisesRegex(edit_compile.PlaybookError, "could not be read"):
            edit_compile.load_playbook("missing", folder)
        self.assertEqual(edit_compile.playbooks(folder), {})


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        self.brief = edit_brief.build_brief(picture_project().project, parse_instruction("motion graphics"))
        self.playbook = edit_compile.load_playbook("motion_graphics")

    def test_the_questions_offer_only_the_brief_s_ids(self):
        schema = edit_compile.choice_schema(self.brief, self.playbook)
        ids = [item.id for item in self.brief.moments]
        self.assertEqual(schema["properties"]["hook"]["enum"], ids)
        self.assertEqual(schema["properties"]["emphasis"]["items"]["enum"], ids)
        self.assertEqual(list(schema["properties"])[0], "why", "Reason free first, constrain late")
        self.assertIn("heart", schema["properties"]["icons"]["items"]["properties"]["icon"]["enum"])

    def test_an_answer_keeps_only_offered_ids_and_checked_words(self):
        second = self.brief.moments[1].id
        answer = {"why": "The second shot is the warmest.", "message": "Mornings together are a gift.",
                  "hook": second, "emphasis": ["M99", self.brief.moments[2].id],
                  "icons": [{"moment": self.brief.moments[2].id, "icon": "moon"}, {"moment": "M99", "icon": "sun"}],
                  "title": {"ur": "قرآن کی آیت", "en": "Quran verse"}, "closing": {"ur": "الحمدللہ", "en": "Thanks"}}
        choices, problems = edit_compile.read_choices(answer, self.brief, self.playbook)
        self.assertEqual(choices.hook, second)
        self.assertEqual(choices.emphasis, [self.brief.moments[2].id])
        self.assertEqual(choices.icons, {self.brief.moments[2].id: "moon"})
        self.assertEqual(choices.title, self.playbook["phrases"]["title"], "A religious claim stays out: the "
                                                                           "phrase bank's title stays")
        self.assertEqual(choices.closing, {"ur": "الحمدللہ", "en": "Thanks"})
        self.assertTrue(any("religious claim" in problem for problem in problems), problems)

    def test_with_no_model_every_slot_has_a_default(self):
        choices, problems, _request = edit_compile.ask_choices(None, self.brief, self.playbook)
        self.assertEqual(choices.hook, self.brief.hook_candidates[0])
        self.assertTrue(choices.emphasis and choices.icons and choices.title)
        self.assertEqual(problems, ["no model: the playbook's own choices"])
        failed, problems, _request = edit_compile.ask_choices(Model(fail=True), self.brief, self.playbook)
        self.assertEqual(failed.to_dict(), choices.to_dict())
        self.assertIn("the model did not answer", problems[0])


class CompileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def compiled(self, editor, words="motion graphics", style=""):
        brief = edit_brief.build_brief(editor.project, parse_instruction(words))
        playbook = edit_compile.load_playbook(style or brief.style)
        choices = edit_compile.default_choices(brief, playbook)
        return brief, playbook, edit_compile.compile_plan(editor.project, brief, playbook, choices,
                                                          languages=["ur", "en"])

    def test_graphics_follow_the_moments_one_at_a_time_within_the_budget(self):
        editor = picture_project()
        brief, playbook, made = self.compiled(editor)
        slots = made.slots
        self.assertLessEqual(len(slots), edit_compile.graphics_budget(playbook, made.duration_ms))
        gap = playbook["budgets"]["min_gap_ms"]
        for first, second in zip(slots, slots[1:]):
            self.assertLessEqual(first.end_ms + gap, second.start_ms, "One graphic at a time, with the gap")
        moves = [slot.move for slot in slots]
        self.assertEqual((moves[0], moves[-1]), ("title", "closing_line"))
        self.assertIn("icon_accent", moves)
        starts = sorted(edit_compile.remap(brief.moment(key).start_ms, made.removed, 2000) for key in
                        [*brief.key_moments])
        icons = [slot for slot in slots if slot.moment and slot.move == "icon_accent"]
        self.assertTrue(icons and all(slot.start_ms in starts or slot.end_ms in [
            edit_compile.remap(brief.moment(slot.moment).end_ms, made.removed, 2000)] for slot in icons),
            "Anchored to key moments, not a grid")
        self.assertEqual(made.cold_open[1], brief.moment(brief.hook_candidates[0]).start_ms, "The hook first")
        auto_plan.dry_run(editor.project, made.steps, {})
        self.assertEqual([(step.cmd, step.error) for step in made.steps if step.error], [])
        auto_plan.apply_plan(editor, auto_plan.Plan("polish", "", made.steps), list(range(len(made.steps))))
        self.assertEqual(editor.project.duration_ms, made.duration_ms)
        source = next(item for item in editor.project.sources if item.name == "family.mp4")
        self.assertEqual((source.source_in_ms, source.source_out_ms), (0, 21000), "Its In / Out set back")
        colours = children_colours(editor.project)
        self.assertNotIn(polish_recipe.GOLD.lower(), colours, "Motion-Graphics Edit is in the Clean Cards look")
        self.assertIn("#0d2232", colours)

    def test_warm_family_keeps_the_gold_look_and_a_slow_push_in(self):
        editor = picture_project()
        _brief, _playbook, made = self.compiled(editor, "warm family", "warm_family")
        self.assertIn("effect.apply_preset", [step.cmd for step in made.steps])
        self.assertFalse(any("Punch-in" in step.reason for step in made.steps))
        auto_plan.apply_plan(editor, auto_plan.Plan("polish", "", made.steps), list(range(len(made.steps))))
        self.assertIn(polish_recipe.GOLD.lower(), children_colours(editor.project))
        self.assertIs(polish_recipe._PALETTE.get(), polish_recipe.PALETTE, "The look is only for that build")

    def test_nothing_touches_a_protected_range(self):
        editor = talk_project()
        brief, playbook, made = self.compiled(editor, "motion graphics for Shorts")
        protected = [(edit_compile.remap(20000, made.removed, 0 if not made.cold_open else
                                         made.cold_open[2] - made.cold_open[1]),
                      edit_compile.remap(28000, made.removed, 0 if not made.cold_open else
                                         made.cold_open[2] - made.cold_open[1]))]
        for slot in made.slots:
            self.assertFalse(slot.start_ms < protected[0][1] and protected[0][0] < slot.end_ms, slot)
        for start, end in made.removed:
            self.assertFalse(start < 28300 and 19700 < end, (start, end))
        self.assertTrue(made.removed, "The long pause is shortened")
        self.assertTrue(any(start >= 39500 and end <= 43000 for start, end in made.removed), made.removed)
        for step in made.steps:
            if step.cmd == "effect.apply_preset" and "Punch-in" in step.reason:
                keys = step.args["keyframes"]["scale"]
                for low, high in zip(keys, keys[1:]):
                    if high["value"] > 1.0 or low["value"] > 1.0:
                        self.assertFalse(low["time_ms"] < 28000 and 20000 < high["time_ms"], (low, high))
        self.assertTrue(any("Punch-in" in step.reason for step in made.steps))
        self.assertTrue(made.cold_open is None or not (made.cold_open[1] < 28000 and 20000 < made.cold_open[2]))
        auto_plan.dry_run(editor.project, made.steps, {})
        self.assertEqual([(step.cmd, step.error) for step in made.steps if step.error], [])

    def test_a_registered_move_builder_is_used(self):
        built = []

        def icon(project, slot, context):
            built.append((slot.move, slot.icon))
            return [auto_plan.Step("marker.add", {"time_ms": slot.start_ms, "name": slot.icon}, "Overlay icon")]
        edit_compile.register_move("icon_accent", icon)
        try:
            _brief, _playbook, made = self.compiled(picture_project())
        finally:
            edit_compile.register_move("icon_accent", None)
        self.assertTrue(built and all(move == "icon_accent" for move, _icon in built))
        self.assertIn("Overlay icon", [step.reason for step in made.steps])
        with self.assertRaises(ValueError):
            edit_compile.register_move("explode", icon)


class FamilyTests(unittest.TestCase):
    """The brain may use everything Cutroom can do: the catalog's commands by move family, steered by the playbook
    and the owner's words; a command added later is offered without a playbook change."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import command_catalog
        command_catalog.install_commands()

    def test_catalog_commands_fall_into_families(self):
        family = edit_compile.command_family
        self.assertEqual([family(command) for command in ("kinetic.insert", "callout.insert", "transition.add",
                                                           "captions.emphasise", "audio.background_nasheed",
                                                           "broll.propose", "timeline.extract_many",
                                                           "effect.color_match", "motion.asset_fetch")],
                         ["overlays", "overlays", "transitions", "captions", "sound", "broll", "structure", "look",
                          "icons"])
        self.assertEqual(family("track.add"), "", "Low-level editing is not a move")
        self.assertEqual(family("overlay.new_thing"), "overlays")
        self.assertEqual(family("zz.unknown", ("color",)), "look", "By its catalog goal tags")
        moves = edit_compile.catalog_moves()
        everything = {spec.id for specs in moves.values() for spec in specs}
        self.assertNotIn("brand.apply", everything, "NOT_FOR_MODELS stays out")
        self.assertIn("kinetic.insert", everything)

    def test_a_newly_added_command_is_offered_and_compiled(self):
        import command_layer
        spec = command_layer.CommandSpec(
            "overlay.glow_ring", "overlay_glow_ring_test", "Glow ring", "A glowing ring around a word.",
            "A key word should glow.", (command_layer.Param("text", "str"), command_layer.Param("start_ms", "int",
                                                                                                 False, 0),
                                        command_layer.Param("duration_ms", "int", False, 2000)), "clip id",
            goals=("graphics",))
        command_layer.register(spec)
        try:
            editor = talk_project()
            brief = edit_brief.build_brief(editor.project, parse_instruction("motion graphics"))
            playbook = edit_compile.load_playbook("motion_graphics")
            families = edit_compile.families_for(playbook, brief.instruction)
            options = edit_compile.moment_options(editor.project, brief, playbook, families)
            self.assertTrue(options and all("overlay.glow_ring" in moves for moves in options.values()), options)
            self.assertIn("kinetic.insert", next(iter(options.values())), "Existing catalog commands too")
            schema = edit_compile.choice_schema(brief, playbook, options=options)
            self.assertIn("overlay.glow_ring", schema["properties"]["moves"]["items"]["properties"]["move"]["enum"])
            request = edit_compile.choice_request(brief, playbook, options=options)
            self.assertIn("overlay.glow_ring = Glow ring: A key word should glow.", request)
            moment = next(key for key in options if key != brief.hook_candidates[0])
            answer = {"hook": brief.hook_candidates[0], "emphasis": [moment],
                      "moves": [{"moment": moment, "move": "overlay.glow_ring"},
                                                      {"moment": moment, "move": "clip.remove"}]}
            choices, problems = edit_compile.read_choices(answer, brief, playbook, options=options)
            self.assertEqual(choices.moves, {moment: "overlay.glow_ring"})
            self.assertIn(f"move 'clip.remove' is not offered for {moment}", problems)
            made = edit_compile.compile_plan(editor.project, brief, playbook, choices, families=families)
            ring = [step for step in made.steps if step.cmd == "overlay.glow_ring"]
            self.assertEqual(len(ring), 1, [step.cmd for step in made.steps])
            self.assertTrue(ring[0].args["text"] and ring[0].args["start_ms"] >= 0, ring[0].args)
        finally:
            command_layer.unregister("overlay.glow_ring")
        self.assertNotIn("overlay.glow_ring", {spec.id for specs in edit_compile.catalog_moves().values()
                                               for spec in specs})

    def test_simple_words_mean_cuts_and_captions_only(self):
        playbook = edit_compile.load_playbook("motion_graphics")
        self.assertEqual(edit_compile.families_for(playbook, parse_instruction("simple, no graphics")),
                         ["structure", "captions", "sound"])
        editor = picture_project()
        brief = edit_brief.build_brief(editor.project, parse_instruction("motion graphics, simple"))
        families = edit_compile.families_for(playbook, parse_instruction("simple"))
        made = edit_compile.compile_plan(editor.project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                         families=families)
        self.assertEqual([step.cmd for step in made.steps if step.cmd in ("title.insert_motion",
                                                                         "effect.apply_preset")], [])
        warm = edit_compile.load_playbook("warm_family")
        self.assertNotIn("transitions", edit_compile.families_for(warm, Instruction()))
        self.assertIn("cards", edit_compile.families_for(warm, parse_instruction("heavy motion graphics")))


class AssetTests(unittest.TestCase):
    """The asset library's icons are offered per key moment by ID; the model picks only from that short list."""

    def test_icons_from_the_library_are_offered_by_id(self):
        self.assertIn("motion.asset_import", auto_plan.NOT_FOR_MODELS, "Importing a file is the owner's")
        hearts = edit_compile.asset_options(["heart"], "icon")
        self.assertTrue(hearts and len(hearts) <= edit_compile.ASSET_CHOICES)
        self.assertTrue(all("heart" in asset for asset in hearts), hearts)
        self.assertEqual(edit_compile.asset_options([], "icon"), [])
        brief = edit_brief.build_brief(picture_project().project, parse_instruction("motion graphics"))
        playbook = edit_compile.load_playbook("motion_graphics")
        families = edit_compile.families_for(playbook, brief.instruction)
        assets = edit_compile.moment_assets(brief, families)
        self.assertEqual(sorted(assets), sorted(brief.key_moments))
        self.assertEqual(edit_compile.moment_assets(brief, ["structure", "captions"]), {}, "No icons when simple")
        schema = edit_compile.choice_schema(brief, playbook, assets=assets)
        moment, offered = next(item for item in assets.items() if item[0] != brief.hook_candidates[0])
        self.assertIn(offered[0], schema["properties"]["assets"]["items"]["properties"]["asset"]["enum"])
        answer = {"hook": brief.hook_candidates[0], "emphasis": [moment],
                  "assets": [{"moment": moment, "asset": offered[0]},
                                                   {"moment": moment, "asset": "lordicon:heart"}]}
        choices, _problems = edit_compile.read_choices(answer, brief, playbook, assets=assets)
        self.assertEqual(choices.assets, {moment: offered[0]})
        built = []
        edit_compile.register_move("icon_accent", lambda project, slot, context: built.append(slot.asset) or [])
        try:
            choices.icons[moment] = "heart"
            edit_compile.compile_plan(picture_project().project, brief, playbook, choices, families=families)
        finally:
            edit_compile.register_move("icon_accent", None)
        self.assertIn(offered[0], built, "The chosen asset reaches the move's builder")


class StartDefaultTests(unittest.TestCase):
    """The instruction line is optional; one-click choices; the last choice per kind of video is remembered."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_an_empty_line_lets_the_video_choose(self):
        picture, talk = picture_project().project, talk_project().project
        self.assertEqual(edit_brief.quick_kind(picture), "family_moment")
        self.assertEqual(edit_brief.quick_kind(talk), "bayan_short")
        self.assertEqual(edit_brief.auto_sentence("family_moment"),
                         "Empty: Cutroom decides from the video. It looks like a family moment, so it makes a Warm "
                         "Family edit.")
        self.assertIn("so it cleans the talk", edit_brief.auto_sentence("bayan_long"))
        self.assertEqual(edit_brief.build_brief(picture, parse_instruction("")).style, "warm_family")
        self.assertEqual(edit_brief.build_brief(talk, parse_instruction("")).style, "reminder_short")

    def test_quick_choices_are_read_like_typed_words(self):
        found = {label: parse_instruction(words) for label, words in edit_brief.QUICK_CHOICES}
        self.assertEqual(found["Motion graphics"].style, "motion_graphics")
        self.assertEqual(found["Calm Bayan"].style, "calm_bayan")
        self.assertEqual(found["Warm family"].style, "warm_family")
        self.assertEqual((found["Reminder Short"].style, found["Reminder Short"].platform),
                         ("reminder_short", "shorts"))
        self.assertEqual((found["Simple captions"].goal, found["Simple captions"].graphics), ("captions", "none"))
        dialog = auto_edit_ui.FinishChoiceDialog(None, None, {"words": None, "auto": "Empty: it chooses."})
        self.assertEqual(dialog.instruction_said.text(), "Empty: it chooses.")
        dialog.quick_buttons["calm bayan"].click()
        self.assertEqual(dialog.instruction.text(), "calm bayan")
        self.assertTrue(dialog.quick_buttons["calm bayan"].isChecked())
        self.assertFalse(dialog.quick_buttons["motion graphics"].isChecked())
        dialog.deleteLater()
        remembered = auto_edit_ui.FinishChoiceDialog(None, None, {"words": "motion graphics", "auto": ""})
        self.assertEqual(remembered.instruction.text(), "motion graphics", "The last choice is filled in")
        self.assertTrue(remembered.quick_buttons["motion graphics"].isChecked())
        remembered.deleteLater()

    def test_the_last_choice_per_kind_is_remembered(self):
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-memory-"))
        memory = edit_brief.InstructionMemory(folder)
        self.assertIsNone(memory.get("family_moment"))
        memory.remember("family_moment", "  motion   graphics ")
        memory.remember("bayan_long", "calm bayan")
        again = edit_brief.InstructionMemory(folder)
        self.assertEqual((again.get("family_moment"), again.get("bayan_long"), again.get("bayan_short")),
                         ("motion graphics", "calm bayan", None))
        again.remember("family_moment", "")
        self.assertEqual(again.get("family_moment"), "", "An empty line is remembered too")
        (folder / edit_brief.MEMORY_FILE).write_text("not json", encoding="utf-8")
        self.assertIsNone(again.get("family_moment"))

    def test_complete_edit_offers_the_remembered_words(self):
        import main_window
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-window-"))
        window = main_window.MainWindow(data_dir=folder / "appdata", offer_recovery=False)
        window._error = mock.Mock()
        try:
            window.editor.reset(picture_project().project, saved=True)
            controller = window.auto_edit
            controller.settings.choose("plan", "ollama", "qwen3:4b")
            starts = []

            def ask(parent, summary=None, *, hide=None, start=None):
                starts.append(dict(start))
                return auto_edit_ui.FinishChoice("preview", "motion graphics" if len(starts) == 1 else "")
            with mock.patch.object(auto_edit_ui, "ask_finish_choice", ask), \
                    mock.patch.object(controller, "_start_complete") as started:
                controller.complete_edit("polish")
                controller.complete_edit("polish")
                controller.complete_edit("polish")
            self.assertEqual([item["words"] for item in starts], [None, "motion graphics", ""])
            self.assertTrue(starts[0]["auto"].startswith("Empty: Cutroom decides from the video."))
            self.assertEqual(started.call_count, 3)
            self.assertEqual(controller._instruction.text, "")
            self.assertTrue((folder / "appdata" / edit_brief.MEMORY_FILE).is_file(), "In the data folder")
        finally:
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


class CraftHookTests(unittest.TestCase):
    """Helper CRAFT's hooks: unknown Urdu words are refused; the craft checks get the goal, the Style DNA and the
    cached frame measures; a fix that makes the draft worse is left out; the scorecard is in the trace."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_an_invented_urdu_word_is_refused_and_the_phrase_bank_stays(self):
        self.assertEqual(polish_recipe.check_text("گھر کی رونق", "ur"), "")
        why = polish_recipe.check_text("زرنگوشی بلاٹا", "ur")
        self.assertIn("Urdu words Cutroom does not know", why)
        brief = edit_brief.build_brief(picture_project().project, parse_instruction("motion graphics"))
        playbook = edit_compile.load_playbook("motion_graphics")
        choices, problems = edit_compile.read_choices(
            {"title": {"ur": "زرنگوشی بلاٹا", "en": "Morning joy"}}, brief, playbook)
        self.assertEqual(choices.title, playbook["phrases"]["title"], "Never corrected by itself (question 183)")
        self.assertTrue(any("does not know" in problem for problem in problems), problems)

    def test_the_checks_get_the_goal_the_style_and_the_cached_measures(self):
        store = mock.Mock()
        ctx = Context(rules=[], vision_store=store, style_dna={"pace": 60})
        found = agent_runtime._check_context(picture_project().project, ctx, "polish")
        self.assertEqual((found["goal"], found["style_dna"]), ("polish", {"pace": 60}))
        self.assertTrue(callable(found["frame_measures"]))
        self.assertNotIn("frame_measures", agent_runtime._check_context(picture_project().project,
                                                                       Context(rules=[]), "polish"))

    def test_a_fix_that_makes_the_draft_worse_is_left_out(self):
        import craft_checks
        project = picture_project().project
        item = {"cmd": "marker.add", "args": {"position_ms": 1000, "name": "x"}, "reason": "a fix", "rule_id": "r"}
        seen = {"notes": []}
        with mock.patch.object(agent_runtime.rules_engine, "fixes", return_value=[item]), \
                mock.patch.object(craft_checks, "no_regression", return_value=(False, "the pace got worse")):
            steps, _items, _left, _used, _ctx = agent_runtime.self_fix(project, project, [], seen, Context(rules=[]))
        self.assertEqual(steps, [])
        self.assertIn("Cutroom's own fixes were left out: the pace got worse", seen["notes"])
        with mock.patch.object(agent_runtime.rules_engine, "fixes", side_effect=[[item], []]), \
                mock.patch.object(craft_checks, "no_regression", return_value=(True, "")), \
                mock.patch.object(agent_runtime, "look", return_value=([], {"notes": []})):
            steps, *_rest = agent_runtime.self_fix(project, project, [], {"notes": []}, Context(rules=[]))
        self.assertEqual([step.cmd for step in steps], ["marker.add"])

    def test_the_scorecard_is_in_the_trace(self):
        import rules_engine
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-rules-"))
        rules = rules_engine.RuleStore(folder / "vidu").effective(goal="polish", aspect="vertical")
        ctx = Context(rules=rules, placeholders={}, known=None, playbook="auto", instruction=Instruction())
        _plan, trace = agent_runtime.run(None, picture_project().project, "polish", ctx)
        card = [line for line in trace.steps[-1].observations if line.startswith("Craft - ")]
        self.assertTrue(card, trace.steps[-1].observations)


class BlindPlanTests(unittest.TestCase):
    """The owner's IMG_7188 edit (17 Nov 2026): Claude (CLI) planned a video it could neither hear (no transcript)
    nor see, and 16 invented titles matched nothing. Blind, the plan adds no text or picture graphics."""

    TEXT_GRAPHICS = ("title.insert_motion", "graphic.add", "graphic.insert_motion_overlay", "kinetic.insert",
                     "graphic.insert_ui_moment", "card.", "icon.", "overlay.")

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _ctx(self, **options):
        import rules_engine
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-blind-"))
        rules = rules_engine.RuleStore(folder / "vidu").effective(goal="polish", aspect="vertical")
        return Context(rules=rules, placeholders={}, known=None, playbook="auto",
                       instruction=parse_instruction("make it nice with animation"), **options)

    def test_a_plan_that_neither_hears_nor_sees_adds_no_guessed_graphics(self):
        plan, trace = agent_runtime.run(None, picture_project().project, "polish", self._ctx())
        guessed = [step.cmd for step in plan.steps if step.cmd.startswith(self.TEXT_GRAPHICS)]
        self.assertEqual(guessed, [], "nothing heard, nothing seen: no titles, words, cards or icons")
        notes = " ".join(trace.steps[-1].decisions)
        self.assertIn("No words were heard and no picture was looked at", notes)


class ColdSpeedTests(unittest.TestCase):
    """The cold brief reads the Video Map's samples instead of seeking the file again (378 s -> 14 s for the
    owner's 21 s 4K clip, 15 November 2026)."""

    def test_the_map_s_one_decode_works_on_a_video_with_no_cut(self):
        import subprocess
        import video_map
        import vision
        from media_engine import discover_tools
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-map-"))
        clip = folder / "still.mp4"
        ffmpeg, _probe = discover_tools()
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=steelblue:s=96x160:r=30:d=2", "-c:v", "libx264", "-preset", "ultrafast", str(clip)],
                       check=True, capture_output=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        store = vision.VisionStore(folder / "data")
        vmap = video_map.build(clip, store=store, models=video_map.Models(), cache_dir=None)
        self.assertTrue(vmap["shots"], "One shot, no error (FFmpeg 9 failed when no frame passed the cut filter)")
        self.assertTrue((Path(store.frame_folder(clip)) / "500.jpg").is_file(), "The 360 px samples are filed")

    def test_frames_faces_and_measures_read_the_sample_grid(self):
        editor = picture_project(duration=90000)
        store = mock.Mock()
        store.frames.side_effect = lambda path, times, height=360, cancel=None: [Path(f"{ms}.jpg") for ms in times]
        polish_recipe.sample_frames(editor.project, store, height=360, snap_ms=500)
        for call in store.frames.call_args_list:
            self.assertTrue(all(ms % 500 == 0 for ms in call.args[1]), call)
            self.assertEqual(call.kwargs["height"], 360)
        store.reset_mock()
        with mock.patch("vision._measure", return_value={"sharpness": 1.0, "luma": 0.5, "clipped": 0.0,
                                                          "motion": 0.05}):
            found = edit_brief.sample_measures(editor.project, store, [500, 1500, 2700])
        self.assertEqual(sorted(found), [500, 1500, 2700])
        asked = [ms for call in store.frames.call_args_list for ms in call.args[1]]
        self.assertTrue(asked and all(ms % 500 == 0 for ms in asked), asked)
        store = mock.Mock()
        store.available.return_value = True
        with mock.patch("vision.face_boxes", return_value=[]):
            faces = polish_recipe.face_map(editor.project, store)
        self.assertTrue(faces and all(at % 500 == 0 for at in faces), sorted(faces)[:5])


class OverlayTests(unittest.TestCase):
    """Icons, accents, key words and labels as fast motion overlays; the cards stay compositions; the owner's
    density (a change about every 2 s) in the Motion-Graphics Edit (the live test of 15 Nov: 7 compositions,
    281.6 s of export for 21 s)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import command_catalog
        command_catalog.install_commands()

    def compiled(self, editor, words, installed, look=None):
        brief = edit_brief.build_brief(editor.project, parse_instruction(words))
        playbook = edit_compile.load_playbook("motion_graphics")
        playbook["look"] = {**playbook["look"], **(look or {})}
        choices = edit_compile.default_choices(brief, playbook)
        with mock.patch.object(edit_compile, "installed_assets", return_value=installed):
            made = edit_compile.compile_plan(editor.project, brief, playbook, choices)
        return brief, made

    def test_icons_and_words_are_overlays_and_the_cards_stay_compositions(self):
        class Everything(set):  # Every asset is in the cache.
            def __contains__(self, item):
                return True
        installed = Everything({"drift:sparkles-twinkle"})
        _brief, made = self.compiled(talk_project(), "motion graphics for Shorts", installed,
                                     look={"text_overlays": True})
        overlays = [step for step in made.steps if step.cmd == edit_compile.OVERLAY]
        presets = {step.args["preset"] for step in overlays}
        self.assertIn("icon_glow", presets)
        # A key word that only repeats the captions' words is left out (the owner, 2 Dec 2026: "a third caption
        # comes at the very top"); the opening headline (the title) may stay.
        self.assertFalse([step for step in overlays if step.args["preset"] == "text_pop"
                          and step.args.get("start_ms", 0) >= edit_compile.OPENING_MS], "no word pop over captions")
        self.assertTrue(any(edit_compile.WORD_ECHO_REASON in note for note in made.notes), made.notes)
        self.assertIn("light_sweep", presets, "The sweep is no longer left out")
        for step in overlays:
            if step.args["preset"] in ("icon_glow", "asset"):
                self.assertIn(step.args["asset_id"], installed, "Only assets on this PC: no download while planning")
            for name in ("x", "y"):
                if name in step.args:
                    self.assertTrue(0 <= step.args[name] <= 1, step.args)
        cards = [step for step in made.steps if step.cmd == "title.insert_motion"]
        self.assertLessEqual(len(cards), 2, [step.reason for step in cards])
        texts = [step for step in overlays if step.args["preset"] in ("text_pop", "light_sweep")]
        auto_plan.dry_run(talk_project().project, texts, {})
        self.assertEqual([step.error for step in texts if step.error], [])

    def test_words_are_cards_by_default(self):
        class Everything(set):
            def __contains__(self, item):
                return True
        _brief, made = self.compiled(talk_project(), "motion graphics for Shorts", Everything({"x"}))
        self.assertFalse([step for step in made.steps if step.cmd == edit_compile.OVERLAY
                          and step.args["preset"] == "text_pop"], "The owner liked the 1641 cards' words")
        self.assertTrue([step for step in made.steps if step.cmd == edit_compile.OVERLAY
                         and step.args["preset"] == "icon_glow"], "The glowing icons stay")
        self.assertTrue(any(step.cmd == "title.insert_motion" and step.reason.startswith(("Key words", "Label"))
                            for step in made.steps), [step.reason for step in made.steps])

    def test_no_asset_on_this_pc_draws_cutroom_s_own_icon(self):
        _brief, made = self.compiled(picture_project(), "motion graphics", set())
        self.assertFalse([step for step in made.steps if step.cmd == edit_compile.OVERLAY
                          and step.args["preset"] in ("icon_glow", "asset")])
        self.assertTrue(any("icon" in step.reason.casefold() and step.cmd == "title.insert_motion"
                            for step in made.steps))
        self.assertEqual(agent_runtime.prefetch_assets(["tabler:heart"]) if
                         __import__("motion_assets").data_dir() is None else [], [])

    def test_something_changes_about_every_two_seconds(self):
        installed = {asset for tag in edit_compile.DEFAULT_ICONS
                     for asset in edit_compile.asset_options([tag], "icon", limit=1)} | {"drift:sparkles-twinkle"}
        _brief, made = self.compiled(picture_project(), "motion graphics", installed)
        edges = sorted((slot.start_ms, slot.end_ms) for slot in made.slots)
        quiet = [later[0] - earlier[1] for earlier, later in zip([(0, 0), *edges], [*edges, (made.duration_ms, 0)])]
        self.assertLessEqual(max(quiet), 2200, (edges, made.duration_ms))  # The playbook's max_quiet_ms.
        self.assertGreaterEqual(len(made.slots), made.duration_ms // 3000, len(made.slots))
        moves = [slot.move for slot in made.slots if slot.reason == "something moves in a quiet stretch"]
        self.assertIn("accent", moves, "Fills take turns: an icon, then a ready accent")
        self.assertIn("word_pop", moves, "... and a word that pops (the owner wants more variety)")
        sweeps = [step for step in made.steps if step.cmd == edit_compile.OVERLAY
                  and step.args["preset"] == "light_sweep"]
        self.assertEqual(len(sweeps), 2, "Across the title and the closing line")
        for first, second in zip(made.slots, made.slots[1:]):
            self.assertLessEqual(first.end_ms, second.start_ms, "Never two graphics at the same moment")
        for step in made.steps:
            if step.reason.startswith("Light sparkles"):
                low, high = edit_compile._span(step)
                self.assertFalse(any(slot.start_ms < high and low < slot.end_ms for slot in made.slots),
                                 "The sparkles never fight another graphic")

    def test_text_never_lands_on_a_face_that_moves_under_it(self):
        project = picture_project().project
        faces = {1000: [(100.0, 300.0, 200.0, 200.0)], 2000: [(700.0, 300.0, 200.0, 200.0)],
                 9000: [(400.0, 1200.0, 200.0, 200.0)]}
        context = {"removed": [], "cold_ms": 0, "brief": None}
        taken = edit_compile._places_taken(project, faces, context, 1000, 2600)
        import rules_engine
        heads = {tuple(round(value) for value in rules_engine.head_box(box)) for boxes in faces.values()
                 for box in boxes[:1]}
        self.assertTrue({tuple(round(value) for value in box) for box in taken} >= {
            tuple(round(value) for value in rules_engine.head_box(faces[1000][0])),
            tuple(round(value) for value in rules_engine.head_box(faces[2000][0]))},
            "Both places the face had during the text are kept clear")
        x, y = edit_compile._overlay_point(project, taken, 0.7, 0.1, "kinetic_words")
        box = ((x - 0.35) * 1080, (y - 0.05) * 1920, 0.7 * 1080, 0.1 * 1920)
        for head in taken[:2 * edit_compile.FACE_WEIGHT]:
            self.assertEqual(polish_recipe._overlap(box, head), 0.0, (box, head))
        del heads

    def test_a_card_moves_to_the_side_before_it_covers_a_head(self):
        project = picture_project().project
        head = (440.0, 200.0, 200.0, 260.0)  # A head in the middle of the top zone.
        x, y, covered = polish_recipe._place(project, 300.0, 200.0, "title_band", [head])
        self.assertEqual(covered, 0.0)
        self.assertLess(y, 0.3 * 1920, "Still in the top zone, at an edge")
        self.assertTrue(x + 300 <= 440 or x >= 640, x)

    def test_card_text_always_fits_its_card(self):
        project = picture_project().project
        for text, family in (("Alhamdulillahwalhamdulillah", polish_recipe.LATIN_FONT),
                             ("Remembering", polish_recipe.LATIN_FONT), ("الحمدللہ یادگار لمحے", polish_recipe.URDU_FONT)):
            lines = polish_recipe._lines(text, family, 90.0, 220.0)
            for line in lines:
                self.assertLessEqual(line.width, 220.0 + 2 * polish_recipe._stroke(family, line.size) + 1,
                                     (text, line.text, line.width))
            self.assertEqual(" ".join(line.text for line in lines), text, "Nothing left out")
        item = polish_recipe.Item("closing_line", {"ur": "الحمدللہ", "en": "Alhamdulillah"})
        box, rows, lower, _rule, _covered = polish_recipe._band_block(project, item, "closing_line", [])
        for line, line_box in rows + lower:
            self.assertGreaterEqual(line_box[0], box[0] - 0.5, line.text)
            self.assertLessEqual(line_box[0] + line_box[2], box[0] + box[2] + 0.5, f"{line.text} fits its card")

    def test_an_empty_map_is_never_a_move(self):
        brief = edit_brief.build_brief(picture_project().project, parse_instruction("motion graphics"))
        playbook = edit_compile.load_playbook("motion_graphics")
        options = edit_compile.moment_options(picture_project().project, brief, playbook,
                                              edit_compile.families_for(playbook, brief.instruction))
        offered = {move for moves in options.values() for move in moves}
        self.assertFalse(offered & {"map.insert", "chart.insert"}, "A picture moment has no words for them")

    def test_the_video_map_s_busy_areas_and_a_readable_colour(self):
        project = picture_project().project
        brief = mock.Mock(busy=[(0, 5000, [0, 1, 2])])  # The top band is busy in this shot.
        taken = edit_compile._places_taken(project, {}, {"removed": [], "cold_ms": 0, "brief": brief}, 1000, 3000)
        self.assertEqual(len(taken), 3)
        _x, y = edit_compile._overlay_point(project, taken, 0.24, 0.14, "title_band")
        self.assertGreater(y, 1 / 3, "Not in the busy top band")
        import cv2
        import numpy as np
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-colour-"))
        for name, value in (("light", 240), ("dark", 15)):
            cv2.imwrite(str(folder / f"{name}.jpg"), np.full((360, 200, 3), value, np.uint8))
        slot = edit_compile.Slot("word_pop", 1000, 3000, words={"": "Joy"})
        import motion_look
        palette = motion_look.look("clean_cards").palette
        for name, wanted in (("light", ("navy", "ink")), ("dark", ("paper", "cream"))):
            store = mock.Mock()
            store.frames.return_value = [folder / f"{name}.jpg"]
            colour = edit_compile._text_colour(project, store, slot, (0.5, 0.5), "clean_cards")
            self.assertIn(colour, [palette[key] for key in wanted], name)

    def test_a_ready_text_piece_takes_the_colour_that_reads_on_the_picture(self):
        """The owner's IMG_7188 review (17 Nov 2026): a ready piece's white words on a light turban could not be
        read; the pieces now take the look's text colour that reads best on the picture behind them."""
        import cv2
        import motion_look
        import numpy as np
        project = picture_project().project
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-piece-"))
        cv2.imwrite(str(folder / "light.jpg"), np.full((360, 200, 3), 235, np.uint8))
        store = mock.Mock()
        store.frames.return_value = [folder / "light.jpg"]
        slot = edit_compile.Slot("preset", 1000, 3000, words={"": "The real secret is a personal brand."},
                                 asset="text_pop#key_phrase", reason="the plan")
        step = edit_compile._preset_step(project, slot, [], ["en"], [], {"store": store, "motion_look": "glass_blue"})
        self.assertIsNotNone(step)
        palette = motion_look.look("glass_blue").palette
        self.assertIn(step.args.get("color"), [palette[key] for key in ("navy", "ink") if key in palette])
        # A phrase is centred across the frame: at x 0.41 its left end ran off the frame (IMG_7188, 13 s).
        heads = [(0.0, 0.0, 300.0, 1920.0)]  # Something on the left pushes a piece to the right.
        step = edit_compile._preset_step(project, slot, heads, ["en"], [], {"store": store})
        self.assertEqual(step.args["x"], 0.5)

    def test_a_title_behind_the_speaker_takes_the_colour_that_reads_on_the_picture(self):
        """Proof run 7 (4 Dec 2026, IMG_7230): the opening title "صبر" behind him was white on a white wall above
        his white turban and could not be read; it now takes the look's colour that reads there, as the pieces do."""
        import cv2
        import motion_look
        import numpy as np
        project = picture_project().project
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-behind-"))
        cv2.imwrite(str(folder / "light.jpg"), np.full((360, 200, 3), 235, np.uint8))
        store = mock.Mock()
        store.frames.return_value = [folder / "light.jpg"]
        slot = edit_compile.Slot("title", 300, 2000, words={"": "Sabr"})
        step = edit_compile._behind_step(slot, ["en"], project, "mono_gold", None, store)
        self.assertIsNotNone(step)
        palette = motion_look.look("mono_gold").palette
        self.assertIn(step.args.get("color"), [palette[key] for key in ("navy", "ink") if key in palette])
        x, y = edit_compile.behind_point(project)
        self.assertEqual(x, 0.5)
        self.assertLess(y, 0.3, "high in the frame, where the title stands")

    def test_a_piece_on_its_own_card_keeps_the_look_s_accent(self):
        """Proof runs 6 and 7 (4 Dec 2026): a line chart over his light turban took the picture's "ink" (#0c0c0e) as
        its colour - but on a card piece that colour is the ACCENT, so the line and its chip were black on the dark
        card: "an empty dark box" that the self-check removed."""
        import cv2
        import motion_overlay
        import numpy as np
        import overlay_renderer
        project = picture_project().project
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-card-"))
        cv2.imwrite(str(folder / "light.jpg"), np.full((360, 200, 3), 235, np.uint8))
        store = mock.Mock()
        store.frames.return_value = [folder / "light.jpg"]
        slot = edit_compile.Slot("preset", 1000, 3200, words={"": "you will see the result"},
                                 asset="line_chart#growth", reason="the plan")
        step = edit_compile._preset_step(project, slot, [], ["en"], [], {"store": store, "motion_look": "mono_gold"})
        self.assertIsNotNone(step)
        self.assertNotIn("color", step.args, "the look's own accent")
        plan = motion_overlay.build_plan("line_chart", 1080, 1920, 30, 2200, text="see the result",
                                         look="mono_gold", **{key: step.args[key] for key in ("x", "y")})
        drawn = overlay_renderer.render_frame(plan, 1800)
        card = drawn[drawn[..., 3] > 250][:, :3].astype(int)
        self.assertGreater(int((card.max(axis=1) > 150).sum()), 500, "the gold line and the chip can be seen")
        # Its size fits the block it is placed in: drawn at 0.86 of the width (929 x 650 px in a Short) it covered
        # his face wherever it went.
        face = [(340.0, 500.0, 400.0, 500.0)]  # x, y, w, h in pixels of the 1080 x 1920 frame
        step = edit_compile._preset_step(project, slot, face, ["en"], [], {"motion_look": "mono_gold"})
        self.assertLessEqual(step.args["size"], 0.52)
        plan = motion_overlay.build_plan("line_chart", 1080, 1920, 30, 2200, text="see the result", look="mono_gold",
                                         **{key: step.args[key] for key in ("x", "y", "size")})
        rows = (overlay_renderer.render_frame(plan, 1800)[..., 3] > 200).any(axis=1).nonzero()[0]  # the solid card
        # The number ring too: 454 px across in a block 307 px high, it reached onto his forehead (proof run 7).
        ring = edit_compile.Slot("preset", 1000, 3200, words={"": "there are 1000 editors on Fiverr"},
                                 asset="number_ring#number", reason="the plan")
        ringed = edit_compile._preset_step(project, ring, face, ["en"], [], {"motion_look": "mono_gold"})
        self.assertLessEqual(ringed.args["size"] * 1080, 0.2 * 1920 + 1)
        edge = 8  # px: the card's rise in its first moments may touch the box's edge
        self.assertTrue(rows[-1] < 500 + edge or rows[0] > 1000 - edge, (rows[0], rows[-1], step.args))


class SafeAreaTests(unittest.TestCase):
    """Captions and every graphic stay inside the platform's safe area (brain_knowledge's platforms)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_strictest_platform_margins_apply(self):
        safe = edit_compile.safe_area("shorts", 1080, 1920)
        self.assertAlmostEqual(safe["top"], 220 / 1920, places=4)       # Instagram's top
        self.assertAlmostEqual(safe["bottom"], 380 / 1920, places=4)
        self.assertAlmostEqual(safe["right"], 160 / 1080, places=4)
        self.assertEqual(edit_compile.safe_area("shorts", 1920, 1080), {}, "A landscape frame is not a Short")

    def test_graphics_stay_inside_the_safe_area(self):
        from composition_data import checked_project
        editor = picture_project()
        _brief = edit_brief.build_brief(editor.project, parse_instruction("motion graphics for Shorts"))
        playbook = edit_compile.load_playbook("motion_graphics")
        made = edit_compile.compile_plan(editor.project, _brief, playbook,
                                         edit_compile.default_choices(_brief, playbook))
        safe = edit_compile.safe_area("shorts", 1080, 1920)
        boxes = 0
        for step in made.steps:
            if step.cmd != "title.insert_motion" or "Sparkles" in step.reason or "sparkles" in step.reason:
                continue
            child = checked_project(step.args["payload"]["project"])
            for source in child.sources:
                graphic = source.graphic
                if graphic is None or graphic.kind == "particles":
                    continue
                boxes += 1
                self.assertGreaterEqual(graphic.y + 1, safe["top"] * 1920, (step.reason, graphic.y))
                self.assertLessEqual(graphic.y + graphic.height - 1, (1 - safe["bottom"]) * 1920,
                                     (step.reason, graphic.y, graphic.height))
        self.assertTrue(boxes)
        self.assertEqual(polish_recipe.SAFE.get(), {}, "Only for that build")

    def test_captions_pass_the_button_area_rule(self):
        import rules_engine
        editor = talk_project()
        brief = edit_brief.build_brief(editor.project, parse_instruction("simple captions"))
        playbook = edit_compile.load_playbook(brief.style)
        made = edit_compile.compile_plan(editor.project, brief, playbook,
                                         edit_compile.default_choices(brief, playbook))
        captions = [step for step in made.steps if step.cmd == "captions.insert_template"]
        self.assertTrue(captions and all(len(text) <= 32 for _start, _end, text in captions[0].args["cues"]))
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-safe-"))
        rules = rules_engine.RuleStore(folder / "vidu").effective(goal="captions", aspect="vertical")
        ctx = Context(rules=rules, placeholders={}, known=None)
        agent_runtime.validate_steps(editor.project, made.steps, ctx,
                                     agent_runtime._check_context(editor.project, ctx, "captions"))
        self.assertEqual([step.error for step in made.steps if step.error], [])


def long_talk(seconds=120, protected=(40000, 52000)):
    """A talk of ``seconds``: a sentence every 4 s (3.5 s of words), none inside the protected range."""
    editor = Editor(Project.new("Long Bayan"))
    editor.set_sequence_settings(width=1920, height=1080, fps=30)
    lines = ["Do you know what patience means?", "It means to hold on when it is hard.", "But it is not silence.",
             "It is trust in what is coming.", "Think of a farmer and his seed.", "He waits for many months.",
             "And still he works every day.", "That is the lesson for all of us."]
    cues, words = [], []
    for index, at in enumerate(range(0, seconds * 1000 - 3500, 4000)):
        if protected and protected[0] - 500 <= at < protected[1]:
            continue
        text = lines[index % len(lines)]
        cues.append([at, at + 3500, text])
        step = 3500 // len(text.split())
        words += [[at + n * step, at + (n + 1) * step - 50, word] for n, word in enumerate(text.split())]
    source = Source(uuid.uuid4().hex, "long.mp4", "long.mp4", "Video", seconds * 1000, True, True, 1920, 1080, 30.0,
                    transcript=cues, transcript_words=words, protected_ranges=[list(protected)] if protected else [])
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
    return editor


class CaptionPlacementTests(unittest.TestCase):
    """EVAL, 17 Nov 2026 (brain_eval talk-en-captions-simple): two captions covered the speaker's face - every
    caption line had the one place of the caption look. A pro editor moves the line that would cover the face."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_caption_line_moves_off_a_face_seen_at_its_time_and_the_others_stay(self):
        import rules_engine
        editor = talk_project(protected=None)
        project = auto_plan.plan_base(editor.project, "captions")
        brief = edit_brief.build_brief(project, parse_instruction("captions for the talk"))
        playbook = edit_compile.load_playbook(brief.style)
        payload = edit_compile.caption_payload(project, brief.platform, playbook.get("captions") if isinstance(
            playbook.get("captions"), dict) else None)
        box = payload["graphic"]
        face = (float(box["x"]) + 200, float(box["y"]), 260.0, 260.0)  # Low in the frame, on the caption line.
        faces = {at: [face] for at in range(4000, 8001, 500)}
        made = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                         faces=faces, goal="captions", instruction=brief.instruction)
        step = next(step for step in made.steps if step.cmd == "captions.insert_template")
        head = rules_engine.head_box(face)
        near = [cue for cue in step.args["cues"] if cue[0] < 8000 + 1200 and cue[1] > 4000 - 1200]
        far = [cue for cue in step.args["cues"] if cue[0] > 12000]
        self.assertTrue(near and far, step.args["cues"])
        for cue in near:
            self.assertEqual(len(cue), 5, f"The line at {cue[0]} ms has its own place: {cue}")
            line = (float(box["x"]), float(cue[4]["y"]), float(box["width"]), float(box["height"]))
            self.assertLessEqual(rules_engine._intersection(line, head), 0.02 * rules_engine._area(head), cue)
            self.assertGreaterEqual(cue[4]["y"], 0.06 * project.height, "inside the safe area")
        self.assertTrue(all(len(cue) == 3 for cue in far), "the lines away from the face keep the look's place")
        self.assertTrue(any("off the speaker's face" in note for note in made.notes), made.notes)
        auto_plan.dry_run(project, made.steps, {}, derived=True)
        self.assertEqual([(item.cmd, item.error) for item in made.steps if item.error], [])
        import copy
        import command_layer
        runner = Editor(copy.deepcopy(project))
        made_ids = command_layer.run(runner, "captions.insert_template", step.args)
        after = runner.project
        by_start = {after.clip(clip_id).start_ms: after.clip(clip_id) for clip_id in made_ids}
        self.assertAlmostEqual(after.source(by_start[near[0][0]].source_id).graphic.y, near[0][4]["y"], places=1)
        self.assertAlmostEqual(after.source(by_start[far[0][0]].source_id).graphic.y, float(box["y"]), places=1)


class ShortLengthTests(unittest.TestCase):
    """Request 109 item 1 (EVAL, 15 Nov): every planner missed a Short's length - nothing was cut. The brain cuts to
    the owner's length: one self-contained passage of a talk, the best parts of a short clip."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def compiled(self, editor, words, goal, style=""):
        project = auto_plan.plan_base(editor.project, goal)
        brief = edit_brief.build_brief(project, parse_instruction(words))
        playbook = edit_compile.load_playbook(style or brief.style)
        choices = edit_compile.default_choices(brief, playbook)
        made = edit_compile.compile_plan(project, brief, playbook, choices, goal=goal, instruction=brief.instruction)
        return project, brief, made

    def test_a_map_without_talk_never_hides_the_transcript(self):
        """EVAL, 16 Nov: the Video Map said 0 % talk, the 45 s Short of a talk was cut as pictures, every cut was
        refused and the 'Short' stayed 295 s."""
        project = long_talk(protected=None).project
        brief = edit_brief.build_brief(project, parse_instruction("make a short, 45 seconds"),
                                       video_map={"moments": [], "talk_share": 0.0})
        self.assertGreater(brief.talk_share, 0.3)

    def test_the_length_the_words_ask_for(self):
        target = edit_compile.length_target
        brief = mock.Mock()
        self.assertEqual(target(brief, parse_instruction("make a short, 45 seconds"), "daily_short"),
                         (45000, 40500, 49500))
        self.assertEqual(target(brief, parse_instruction("reminder short, under 60 seconds"), "polish"),
                         (51000, 42000, 60000))
        self.assertTrue(parse_instruction("60 second tak").length_max)
        self.assertEqual(target(brief, parse_instruction(""), "daily_short")[0], 45000, "A Short with no length")
        self.assertEqual(target(brief, parse_instruction("warm"), "polish"), (0, 0, 0))

    def test_a_short_from_a_long_talk_is_one_whole_passage_of_the_length(self):
        editor = long_talk()
        project, brief, made = self.compiled(editor, "is bayan se ek short banao, 30 second", "daily_short")
        self.assertTrue(27000 <= made.duration_ms <= 33000, (made.duration_ms, made.notes))
        import shorts_finder
        starts = {sentence.start_ms for sentence in shorts_finder.gather(project).sentences}
        kept_from = made.removed[0][1] if made.removed and made.removed[0][0] == 0 else 0
        self.assertTrue(any(abs(kept_from + 150 - start) <= 160 for start in starts), "It starts on a sentence")
        for start, end in made.removed:
            self.assertFalse(40000 < start < 52000 or 40000 < end < 52000, "The recitation whole or out")
        auto_plan.dry_run(project, made.steps, {}, derived=True)
        self.assertEqual([(step.cmd, step.error) for step in made.steps if step.error], [])

    def test_a_reminder_under_a_ceiling_and_a_short_clip_made_shorter(self):
        _project, _brief, made = self.compiled(long_talk(protected=None), "reminder short, under 60 seconds",
                                               "polish", "reminder_short")
        self.assertTrue(42000 <= made.duration_ms <= 60000, made.duration_ms)
        editor = picture_project(duration=36500)
        project, brief, made = self.compiled(editor, "warm for Reels, 15 seconds", "polish", "warm_family")
        self.assertTrue(13500 <= made.duration_ms <= 16500, (made.duration_ms, made.removed))
        hook = brief.moment(edit_compile.default_choices(brief, edit_compile.load_playbook("warm_family")).hook)
        self.assertFalse(any(start < hook.end_ms and hook.start_ms < end for start, end in made.removed),
                         "The hook part is kept")


class DraftTranscriptShortTests(unittest.TestCase):
    """A Draft (Whisper) transcript: word times touch each other and full stops are rare (the EVAL Urdu talks: 6
    pauses of 0.3 s or more in 295 s). The Short's edges are then the talk's own pauses, every cut keeps the
    handle, and captions stay readable (one mis-timed word must not fail them all)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_short_cuts_at_the_talk_s_own_pauses(self):
        editor = Editor(Project.new("Draft"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        words, cues, at = [], [], 0
        pauses = {20000, 66000, 120000}  # The only places with room for a clean cut.
        # The one full stop is before the pause at 66 s: a Short is vertical, and 'A Short ends on a whole
        # sentence' sees no sentence end at a 450 ms pause without one (17 Nov: such a passage was refused).
        while at < 180000:
            end = at + 400
            words.append([at, end, f"lafz{len(words)}" + ("." if end <= 66000 < end + 400 else "")])
            at = end + (450 if any(end <= pause < end + 400 for pause in pauses) else 0)
        for start in range(0, 180000, 10000):  # Cues every 10 s, no full stops.
            cues.append([start, start + 9900, " ".join(f"lafz{start + n}" for n in range(20))])
        source = Source(uuid.uuid4().hex, "draft.mp4", "draft.mp4", "Video", 182000, True, True, 1920, 1080, 30.0,
                        transcript=cues, transcript_words=words)
        editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=182000)
        project = auto_plan.plan_base(editor.project, "daily_short")
        brief = edit_brief.build_brief(project, parse_instruction("make a short, 45 seconds"))
        playbook = edit_compile.load_playbook("reminder_short")
        choices = edit_compile.default_choices(brief, playbook)
        made = edit_compile.compile_plan(project, brief, playbook, choices, goal="daily_short",
                                         instruction=brief.instruction)
        self.assertTrue(40500 <= made.duration_ms <= 49500, (made.duration_ms, made.removed))
        timeline = edit_compile._timeline_words(project)
        for start, end in made.removed:
            for edge in (start, end):
                if 0 < edge < project.duration_ms:
                    self.assertFalse(any(low - 150 < edge < high + 150 for low, high in timeline),
                                     f"A cut at {edge} keeps the handle beside every word")

    def test_a_vertical_short_ends_on_a_sentence_and_never_at_a_pause_inside_a_long_word(self):
        """EVAL, 17 Nov: a 45 s Short of a Draft Urdu talk stayed 294.6 s. Its passage ended at a short pause in
        the middle of a sentence, so 'A Short ends on a whole sentence' refused the cut and the plan dropped every
        cut; the next try started at a 'pause' that a longer, overlapping word ran across (an unclean cut, left
        out). A vertical Short ends where the rule sees a sentence end (a full stop or a long pause) and its edges
        are real pauses, the nearest length when none fits exactly."""
        editor = Editor(Project.new("Draft vertical"))
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        # Short pauses (450 ms) after: 20 s and 65 s mid-sentence, 76 s after a full stop; 31 s is no pause at
        # all - a long word (30.5-32 s) runs across the gap between its neighbours.
        mid, stop, fake = {20000, 65000}, {76000}, 31000
        words, at = [], 0
        while at < 180000:
            end = at + 400
            text = f"lafz{len(words)}"
            if any(end <= point < end + 400 for point in stop | {fake}) or (len(words) % 12 == 11 and not any(
                    end <= point < end + 400 for point in mid)):
                text += "."
            words.append([at, end, text])
            at = end + (450 if any(end <= point < end + 400 for point in mid | stop | {fake}) else 0)
        words.append([30500, 32000, "lambaa"])
        words.sort()
        cues = [[start, start + 9900, " ".join(word[2] for word in words if start <= word[0] < start + 9900)]
                for start in range(0, 180000, 10000)]
        source = Source(uuid.uuid4().hex, "draft.mp4", "draft.mp4", "Video", 182000, True, True, 1080, 1920, 30.0,
                        transcript=cues, transcript_words=words)
        editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=182000)
        project = auto_plan.plan_base(editor.project, "daily_short")
        brief = edit_brief.build_brief(project, parse_instruction("make a short for YouTube Shorts, 45 seconds"))
        playbook = edit_compile.load_playbook("reminder_short")
        choices = edit_compile.default_choices(brief, playbook)
        made = edit_compile.compile_plan(project, brief, playbook, choices, goal="daily_short",
                                         instruction=brief.instruction, repeats=False)
        self.assertTrue(30000 <= made.duration_ms <= 60000, (made.duration_ms, made.removed, made.notes))
        outer = [item for item in made.removed if item[1] >= project.duration_ms - 1]
        self.assertTrue(outer, made.removed)
        heard = [word for word in words if word[1] <= outer[0][0]]
        self.assertTrue(heard[-1][2].endswith("."), f"The Short ends on a full stop: {heard[-1]}")
        for start, end in made.removed:
            for edge in (start, end):
                self.assertFalse(30500 - 150 < edge < 32000 + 150, f"No cut inside the long word: {edge}")
        auto_plan.dry_run(project, made.steps, {}, derived=True)
        self.assertEqual([(step.cmd, step.error) for step in made.steps if step.error], [])

    def test_captions_from_a_draft_transcript_stay_readable(self):
        cues = edit_compile._readable_cues([[0, 400, "a very long line of many words"], [400, 2600, "next"],
                                            [3000, 3300, "x"], [9000, 18000, "a long one"]], 32)
        for start, end, text in cues:
            self.assertGreaterEqual(end - start, edit_compile.MIN_CAPTION_MS, cues)
            self.assertLessEqual(end - start, edit_compile.MAX_CAPTION_MS, cues)
            self.assertLessEqual(len(text) / ((end - start) / 1000), edit_compile.MAX_CAPTION_CPS, cues)
            self.assertLessEqual(len(text.split()), edit_compile.MAX_CAPTION_WORDS, cues)
        self.assertEqual(edit_compile._safe_cut(1000, [(800, 1300), (1250, 1600)], 150) in (650, 1750), True)

    def test_the_captions_end_with_the_picture_never_on_black(self):
        # Proof run 7 (4 Dec 2026): the last caption "give up." ran to 48.3 s, the picture ended at 46.8 s - the video
        # ended on 1.5 s of black and silence, and the review spent its three rounds moving captions.
        cues = [[44700, 45271, "see the"], [45271, 45844, "result as"], [45844, 46545, "long as you"],
                [46545, 47375, "just don't"], [47375, 48275, "give up."]]
        fitted = edit_compile._inside_the_picture(cues, 46800)
        self.assertEqual([cue[2] for cue in fitted], [cue[2] for cue in cues], "every word kept")
        self.assertEqual(fitted[-1][1], 46800)
        for (start, end, _text), following in zip(fitted, fitted[1:] + [None]):
            self.assertGreaterEqual(end - start, 700)
            if following:
                self.assertLessEqual(end, following[0], "never two at once")
        self.assertEqual(edit_compile._inside_the_picture(cues[:2], 46800), cues[:2], "inside already: as it was")
        project = picture_project().project
        self.assertEqual(edit_compile._picture_end(project, [(1000, 2000)], 0), project.duration_ms - 1000)

    def test_short_word_captions_join_into_one_line_instead_of_flashing(self):
        # Proof run 7 (4 Dec 2026), fast speech: "people" and "really" showed 0.44 s each - joined they make 0.89 s,
        # still under the 0.9 s rule, so the old join left them as two flashes. 11 of 58 cards were under 0.7 s.
        cues = edit_compile._readable_cues([[0, 443, "people"], [443, 886, "really"], [886, 1290, "want"],
                                            [3000, 4500, "a long pause after"]], edit_compile.WORD_CAPTION_CHARS)
        self.assertEqual(cues[0][2], "people really want", cues)
        self.assertGreaterEqual(cues[0][1] - cues[0][0], 1000)
        self.assertEqual(len(cues), 2)
        for _start, _end, text in cues:
            self.assertLessEqual(len(text), edit_compile.WORD_CAPTION_CHARS, "still one line")


class TaughtPlacementTests(unittest.TestCase):
    """A style learned from reference videos (REFSTYLE / TEACH) says where its words go, how big, and where its
    captions sit: the compiler follows it (the layouts' own places when it says "auto")."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_taught_text_zone_side_and_size(self):
        self.assertEqual(edit_compile.text_place({"placement": {"text_zone": "auto"}}), {})
        place = edit_compile.text_place({"placement": {"text_zone": "bottom", "text_side": "left",
                                                       "text_size": "large"}})
        self.assertEqual(place, {"zone": "bottom", "side": "left", "scale": 1.25})
        project = picture_project().project
        token = polish_recipe.TEXT_PLACE.set(place)
        try:
            self.assertEqual(polish_recipe._zones(project, "title_band")[0], 0.62, "The bottom zone first")
            x, y, _covered = polish_recipe._place(project, 300.0, 150.0, "title_band", [])
            sizes = polish_recipe._sizes(project, "title_band")
        finally:
            polish_recipe.TEXT_PLACE.reset(token)
        self.assertGreater(y, 0.5 * 1920)
        self.assertLess(x, 0.2 * 1080, "On the left")
        self.assertAlmostEqual(sizes["main"], 1080 * 0.09 * 1.25, places=3)
        self.assertEqual(polish_recipe._zones(project, "title_band")[0], 0.17, "Only for that build")
        brief = edit_brief.build_brief(project, parse_instruction("motion graphics"))
        playbook = edit_compile.load_playbook("motion_graphics")
        playbook["placement"] = {**playbook["placement"], "text_zone": "bottom"}
        made = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook))
        from composition_data import checked_project
        title = next(step for step in made.steps if step.reason.startswith("Title"))
        boxes = [source.graphic for source in checked_project(title.args["payload"]["project"]).sources
                 if source.graphic is not None and source.graphic.kind == "text"]
        self.assertTrue(boxes and all(graphic.y > 0.45 * 1920 for graphic in boxes), "The title sits low")

    def test_titles_never_cover_the_captions(self):
        from composition_data import checked_project
        project = talk_project().project
        brief = edit_brief.build_brief(project, parse_instruction("motion graphics for Shorts"))
        playbook = edit_compile.load_playbook("motion_graphics")
        made = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook))
        captions = [step for step in made.steps if step.cmd == "captions.insert_template"]
        self.assertTrue(captions)
        box = edit_compile._caption_box(captions)
        for step in made.steps:
            if step.cmd != "title.insert_motion":
                continue
            for source in checked_project(step.args["payload"]["project"]).sources:
                graphic = source.graphic
                if graphic is not None and graphic.kind == "text":
                    self.assertEqual(polish_recipe._overlap((graphic.x, graphic.y, graphic.width, graphic.height),
                                                            box), 0.0, step.reason)

    def test_the_taught_caption_place_and_size(self):
        project = talk_project().project
        plain = edit_compile.caption_payload(project, "shorts")["graphic"]
        upper = edit_compile.caption_payload(project, "shorts", {"position": "upper", "size": "large"})["graphic"]
        self.assertLess(upper["y"], 0.3 * 1920)
        self.assertGreaterEqual(upper["y"], 220 / 1920 * 1920 - 1, "Still inside the safe area")
        self.assertAlmostEqual(upper["font_size"], plain["font_size"] * 1.2, places=1)
        same = edit_compile.caption_payload(project, "shorts", {"position": "lower", "size": "medium"})["graphic"]
        self.assertEqual((same["y"], same["font_size"]), (plain["y"], plain["font_size"]))


def whisper_talk(seconds=120, width=1920, height=1080, overlap_at=(), repeat_at=None):
    """(helper BAYAN) A talk as whisper writes it: lines that touch, words spread evenly over each line, and at
    ``overlap_at`` a 1-word line that overlaps the next line (as in the golden Urdu talk at 290.2 s)."""
    editor = Editor(Project.new("Bayan"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    lines = ["Do you know what patience means?", "It means to hold on when it is hard.", "But it is not silence.",
             "It is trust in what is coming.", "Think of a farmer and his seed.", "He waits for many months.",
             "And still he works every day.", "That is the lesson for all of us."]
    cues, words, at, index = [], [], 0, 0
    while at < seconds * 1000 - 4000:
        text = lines[index % len(lines)]
        if repeat_at is not None and at == repeat_at:
            text = lines[(index - 1) % len(lines)]  # The speaker says the last sentence again.
        cues.append([at, at + 4000, text])
        step = 4000 // len(text.split())
        words += [[at + n * step, at + (n + 1) * step, word] for n, word in enumerate(text.split())]
        if at in overlap_at:
            cues.append([at + 3990, at + 8000, "word"])
        at += 4000
        index += 1
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", seconds * 1000, True, True, width, height,
                    30.0, transcript=cues, transcript_words=words)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
    editor.set_islamic_video("on")
    return editor


class BayanProblemTests(unittest.TestCase):
    """Helper BAYAN's findings on the golden 5-minute Urdu talks (15 Nov 2026)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import command_catalog
        command_catalog.install_commands()

    def compiled(self, project, words, goal="polish", style=""):
        base = auto_plan.plan_base(project, goal)
        brief = edit_brief.build_brief(base, parse_instruction(words))
        playbook = edit_compile.load_playbook(style or brief.style)
        choices = edit_compile.default_choices(brief, playbook)
        made = edit_compile.compile_plan(base, brief, playbook, choices, goal=goal, instruction=brief.instruction,
                                         islamic=True)
        auto_plan.dry_run(base, made.steps, {}, derived=goal in auto_plan.DERIVED_GOALS)
        return base, brief, made

    def test_overlapping_whisper_lines_do_not_lose_every_caption(self):
        _base, _brief, made = self.compiled(whisper_talk(overlap_at=(40000, 80000)).project, "calm bayan")
        captions = [step for step in made.steps if step.cmd == "captions.insert_template"]
        self.assertTrue(captions, made.notes)
        self.assertEqual([step.error for step in captions], [""], "The captions pass the caption rules")

    def test_no_cut_the_rule_refuses_is_planned(self):
        """BAYAN's 'passage edge inside a word': whisper's words touch everywhere here, so NO cut can keep the
        cut rule's handle; the brain plans no refused cut (and says why) instead of a refused one."""
        _base, _brief, made = self.compiled(whisper_talk(seconds=300, width=1080, height=1920).project,
                                            "make a short for YouTube Shorts, 45 seconds", goal="daily_short")
        self.assertEqual([step.error for step in made.steps if step.cmd == "timeline.extract_many"
                          and step.error], [])
        self.assertTrue(any("cut" in note for note in made.notes), made.notes)

    def test_a_calm_bayan_s_lower_third_is_at_the_start(self):
        _base, _brief, made = self.compiled(whisper_talk(seconds=300).project, "calm bayan", style="calm_bayan")
        labels = [slot for slot in made.slots if slot.move == "lower_third"]
        self.assertTrue(labels, made.notes)
        self.assertLessEqual(labels[0].start_ms, 10000, labels)
        self.assertNotIn("captions.emphasise", [step.cmd for step in made.steps], "A calm talk's captions are plain")

    def test_a_repeated_sentence_is_taken_out_of_a_clean_bayan(self):
        _base, _brief, made = self.compiled(whisper_talk(repeat_at=20000).project,
                                            "calm bayan, lambi khamoshi hata do", style="calm_bayan")
        self.assertTrue(any(start <= 20200 and end >= 23800 or start <= 16200 and end >= 19800
                            for start, end in made.removed), made.removed)

    def test_a_dhikr_said_three_times_is_never_cut(self):
        editor = Editor(Project.new("Dhikr"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        said = ["subhan", "allahi", "wabihamdihi"] * 3 + ["and", "now", "the", "lesson", "begins", "here"]
        words = [[n * 500, n * 500 + 450, word] for n, word in enumerate(said)]
        source = Source(uuid.uuid4().hex, "d.mp4", "d.mp4", "Video", 60000, True, True, 1920, 1080, 30.0,
                        transcript=[[0, 8000, " ".join(said)]], transcript_words=words)
        editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=60000)
        brief = edit_brief.build_brief(editor.project, Instruction())
        self.assertEqual(edit_compile._repeat_ranges(editor.project, brief), [], "A dhikr is meant, not a slip")

    def test_graphics_are_not_placed_for_a_cut_that_failed(self):
        editor = whisper_talk(seconds=300, width=1080, height=1920)
        ctx = Context(rules=__import__("rules_engine").RuleStore(Path(tempfile.mkdtemp()) / "vidu").effective(
            goal="daily_short", aspect="vertical"), placeholders={}, known=None, playbook="auto",
            instruction=parse_instruction("make a short for YouTube Shorts, 45 seconds"), brain_planner="choose")
        plan, _trace = agent_runtime.run(None, editor.project, "daily_short", ctx)
        failed = [step for step in plan.steps if step.cmd == "timeline.extract_many" and step.error]
        self.assertEqual(failed, [], "A refused cut is planned again without it")


class TrainingStyleTests(unittest.TestCase):
    """The owner's training batch as a style (docs/research/training-batch1/README.md): a change about every
    1.1-1.5 s, a headline by about 1.3 s, captions at chest height with one key word in a second font, one main
    graphic at a time, designed stages about a fifth of the time, headlines high."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import command_catalog
        command_catalog.install_commands()

    def test_the_words_reach_the_style(self):
        for words in ("talking head", "make a motion short", "edit like my training videos", "training style"):
            self.assertEqual(parse_instruction(words).style, "talking_head_motion_short", words)
        self.assertEqual(edit_brief.choose_style("bayan_short", parse_instruction("motion graphics")),
                         "talking_head_motion_short", "A talk Short with motion graphics")
        self.assertEqual(edit_brief.choose_style("family_moment", parse_instruction("motion graphics")),
                         "motion_graphics")

    def test_a_talk_in_the_training_style(self):
        class Everything(set):
            def __contains__(self, item):
                return True
        project = long_talk(seconds=60, protected=None).project
        project = auto_plan.plan_base(project, "daily_short")
        brief = edit_brief.build_brief(project, parse_instruction("edit like my training videos"))
        playbook = edit_compile.load_playbook(brief.style)
        self.assertEqual(playbook["id"], "talking_head_motion_short")
        with mock.patch.object(edit_compile, "installed_assets", return_value=Everything({"x"})):
            made = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook))
        title = next(slot for slot in made.slots if slot.move == "title")
        self.assertLessEqual(title.start_ms, 1300, "The headline by 1.3 s")
        # A change every 1.1-1.5 s (the README) - a graphic, a new caption, a punch-in or a jump cut (16 Nov: no
        # filler graphics on a talk; the words come from the talk, the rest is carried by the picture and the cuts).
        cues = next(step for step in made.steps if step.cmd == "captions.insert_template").args["cues"]
        cold = (made.cold_open[2] - made.cold_open[1]) if made.cold_open else 0
        punches = {edit_compile.remap(key["time_ms"], made.removed, cold) for step in made.steps
                   if step.cmd == "effect.apply_preset" for key in step.args["keyframes"].get("scale", [])}
        jumps = {edit_compile.remap(start, made.removed, cold) for start, _end in made.removed}  # Jump cuts.
        changes = sorted({at for slot in made.slots for at in (slot.start_ms, slot.end_ms)}
                         | {cue[0] for cue in cues} | punches | jumps | {0, made.duration_ms})
        self.assertLessEqual(max(later - earlier for earlier, later in zip(changes, changes[1:])), 1500, changes)
        bank = {text for phrase in edit_compile.load_playbook(brief.style)["phrases"].values()
                for texts in phrase.values() for text in ([texts] if isinstance(texts, str) else texts)}
        shown = {text for slot in made.slots for text in slot.words.values()}
        self.assertFalse(shown & bank, "No Islamic phrase bank on a talk that is not an Islamic video")
        said = " ".join(cue[2] for cue in project.sources[0].transcript).lower()
        self.assertTrue(all(word.lower() in said for text in shown for word in text.split()), shown)
        stages = sum(slot.end_ms - slot.start_ms for slot in made.slots if slot.move == "card_scene")
        self.assertLessEqual(stages, 0.22 * made.duration_ms + 1)
        presets = {step.args.get("preset") for step in made.steps if step.cmd == edit_compile.OVERLAY}
        self.assertTrue({"text_pop", "icon_glow"} <= presets, presets)
        captions = next(step for step in made.steps if step.cmd == "captions.insert_template")
        self.assertAlmostEqual(captions.args["payload"]["graphic"]["y"] / project.height, 0.56, places=2)
        style = next(step for step in made.steps if step.cmd == "captions.apply_style")
        self.assertEqual(style.args.get("style"), "serif_accent", "The style's serif key word (caption library)")
        for first, second in zip(made.slots, made.slots[1:]):
            self.assertLessEqual(first.end_ms, second.start_ms, "One main graphic at a time")


class Everything(set):
    """installed_assets() stand-in: every asset is on this PC."""

    def __contains__(self, item):
        return True


MASK = {"key": "0" * 24, "in_ms": 0, "duration_ms": 10000, "rate": "30", "width": 256, "height": 144}


class BehindSpeakerTests(unittest.TestCase):
    """The owner's decision 67 (16 Nov): big words behind the speaker - title.behind_speaker makes the title and puts
    it behind the speaker in ONE undo; the edit brain uses it on key moments only, at most 3 a minute, at least 8 s
    apart, never over recitation; a calm or warm style once, on the title."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import command_catalog
        command_catalog.install_commands()

    def test_the_command_makes_the_title_and_the_cut_out_in_one_undo(self):
        import command_fixtures
        from project import plain_data
        editor, refs = command_fixtures.basic()
        before = plain_data(editor.project)
        made = editor.insert_title_behind_speaker("Sabr", 1000, 2000, speaker_clip_id=refs["v1a"], record=MASK)
        project = editor.project
        title, cutout = project.clip(made["title_clip_id"]), project.clip(made["cutout_clip_id"])
        self.assertEqual(project.source(title.source_id).graphic.text, "SABR")
        self.assertEqual((title.start_ms, title.duration_ms), (1000, 2000))
        order = [track.id for track in project.tracks if track.kind == "Video"]
        self.assertEqual(order.index(cutout.track_id), order.index(title.track_id) + 1, "The speaker above the words")
        self.assertEqual(cutout.subject_mask, MASK)
        # The natural edits of IMG_7188 (17 Nov 2026): the words reached into the 5 % safe margin and were refused,
        # and his cut-out on top hid the captions on his chest. The words and the cut-out go right above his
        # picture, under every other title and caption.
        box, width = project.source(title.source_id).graphic, project.width
        self.assertGreaterEqual(box.x, 0.05 * width)
        self.assertLessEqual(box.x + box.width, 0.95 * width)
        self.assertEqual(order.index(title.track_id), order.index(project.clip(refs["v1a"]).track_id) + 1)
        self.assertLess(order.index(cutout.track_id), order.index(project.clip(refs["title"]).track_id),
                        "the other title stays on top of his cut-out")
        editor.undo()
        self.assertEqual(plain_data(editor.project), before, "One undo takes both away")
        for words, duration in (("one two three four five", 2000), ("Sabr", 100)):
            with self.assertRaises(ValueError):
                editor.insert_title_behind_speaker(words, 1000, duration, speaker_clip_id=refs["v1a"], record=MASK)
        self.assertEqual(plain_data(editor.project), before, "A refusal changes nothing")
        # Natural edit 2 (17 Nov 2026): "EDITORS MAKE MONEY" at 158 px on a 720-wide frame wrapped in a one-line box
        # - its top was cut by the frame and the rest hid behind his head.
        # The real drawn lines need Qt running: the title is measured with its own font (4 Dec 2026).
        from caption_styles import _widest, drawn_lines
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        editor.set_sequence_settings(width=720, height=1280, fps=30)
        made = editor.insert_title_behind_speaker("Editors make money", 1000, 2500, speaker_clip_id=refs["v1a"],
                                                  record=MASK)
        box = editor.project.source(editor.project.clip(made["title_clip_id"]).source_id).graphic
        lines = box.text.split("\n")
        # One line: a second one hides behind his turban (natural edit 3: "HOW EDITORS / M...Y").
        self.assertEqual(lines, ["EDITORS MAKE MONEY"])
        # Inside its box as DRAWN (measured; the 0.66-a-letter guess it stood in for was wrong both ways).
        self.assertEqual(drawn_lines(box), 1, box.font_size)
        self.assertLessEqual(_widest(box), box.width, box.font_size)
        self.assertGreaterEqual(box.height, len(lines) * 1.2 * box.font_size)
        self.assertGreaterEqual(box.y, 0.05 * 1280)
        # Proof run 7 (4 Dec 2026): "PERSONAL BRAND" in the wide Montserrat Bold of the Mono Gold look passed the
        # 0.66 guess but was DRAWN on two lines; the second hid behind his turban. The real drawn lines count.
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        made = editor.insert_title_behind_speaker("Personal Brand", 1000, 2500, speaker_clip_id=refs["v1a"],
                                                  record=MASK, look="mono_gold")
        box = editor.project.source(editor.project.clip(made["title_clip_id"]).source_id).graphic
        self.assertEqual(drawn_lines(box), 1, box.font_size)
        self.assertGreaterEqual(box.font_size, 80, "still big")
        # Proof run 8 (4 Dec 2026, IMG_7230): the letter-count guess made the Urdu "صبر والوں کے لیے" 92 px; its
        # narrow letters fit ONE drawn line far bigger, so the real measure starts at the size asked for.
        made = editor.insert_title_behind_speaker("صبر والوں کے لیے", 4000, 2500, speaker_clip_id=refs["v1a"],
                                                  record=MASK, look="mono_gold")
        box = editor.project.source(editor.project.clip(made["title_clip_id"]).source_id).graphic
        self.assertEqual(drawn_lines(box), 1, box.font_size)
        self.assertGreater(box.font_size, 120, "bigger than the letter-count guess of 92 px")
        # Proof run 9 (4 Dec 2026, IMG_7188): starting at the size asked for, the shrinking stopped at 35 % of it -
        # "MAKE MONEY EDITING" stayed on two lines, the second behind his turban. It shrinks as far as before.
        made = editor.insert_title_behind_speaker("Make money editing", 7000, 2500, speaker_clip_id=refs["v1a"],
                                                  record=MASK, look="mono_gold")
        box = editor.project.source(editor.project.clip(made["title_clip_id"]).source_id).graphic
        self.assertEqual(drawn_lines(box), 1, box.font_size)
        self.assertLessEqual(_widest(box), box.width, box.font_size)

    def test_a_refusal_after_the_title_is_made_changes_nothing(self):
        """No person mask: the refusal comes after the track and the title were added (17 Nov 2026, the stress test
        found both left behind). Alone and inside an outer group, the project stays as it was."""
        import command_fixtures
        import command_layer
        from project import plain_data
        editor, refs = command_fixtures.basic()
        before, steps = plain_data(editor.project), len(editor._undo)
        with self.assertRaisesRegex(ValueError, "person mask"):
            editor.insert_title_behind_speaker("Sabr", 1000, 2000, speaker_clip_id=refs["v1a"])
        self.assertEqual(plain_data(editor.project), before, "a refusal on its own changes nothing")
        self.assertEqual(len(editor._undo), steps, "and leaves no undo step")
        with command_layer.group(editor, "A plan"):
            editor.add_track("Audio")
            planned = plain_data(editor.project)
            with self.assertRaisesRegex(ValueError, "person mask"):
                editor.insert_title_behind_speaker("Sabr", 1000, 2000, speaker_clip_id=refs["v1a"])
            self.assertEqual(plain_data(editor.project), planned, "inside a plan only its own changes go")

    def compiled(self, style, masked=True, seconds=120):
        project = long_talk(seconds=seconds).project
        if masked:
            project.clips[0].subject_mask = dict(MASK)
        brief = edit_brief.build_brief(project, parse_instruction(""))
        playbook = edit_compile.load_playbook(style)
        with mock.patch.object(edit_compile, "installed_assets", return_value=Everything({"x"})):
            made = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook))
        return made, [step for step in made.steps if step.cmd == edit_compile.BEHIND]

    def test_motion_styles_put_key_moments_behind_the_speaker_within_the_limits(self):
        for style in ("motion_graphics", "talking_head_motion_short"):
            made, behind = self.compiled(style)
            self.assertGreaterEqual(len(behind), 2, style)
            self.assertLessEqual(len(behind), 3 * made.duration_ms / 60000, style)
            starts = sorted(step.args["start_ms"] for step in behind)
            self.assertTrue(all(later - earlier >= 8000 for earlier, later in zip(starts, starts[1:])), starts)
            cold = (made.cold_open[2] - made.cold_open[1]) if made.cold_open else 0
            protected = [(edit_compile.remap(start, made.removed, cold), edit_compile.remap(end, made.removed, cold))
                         for start, end in [(40000, 52000)]]
            for step in behind:
                end = step.args["start_ms"] + step.args["duration_ms"]
                self.assertFalse(edit_compile._hits(step.args["start_ms"], end, protected), step.args)
                self.assertLessEqual(len(step.args["text"].split()), 4)

    def test_a_calm_style_puts_only_its_title_behind_and_no_mask_means_none(self):
        for style in ("calm_bayan", "warm_family"):
            made, behind = self.compiled(style)
            titles = [slot for slot in made.slots if slot.move == "title"]
            self.assertLessEqual(len(behind), 1, style)
            if behind:
                self.assertEqual(behind[0].args["start_ms"], titles[0].start_ms, "Only the title")
        _made, behind = self.compiled("motion_graphics", masked=False)
        self.assertEqual(behind, [], "Without a person mask the words stay in front")
        self.assertEqual(edit_compile.behind_rule({"text_behind": {"where": "key_moments"}})["per_minute"], 3)
        self.assertEqual(edit_compile.behind_rule({})["where"], "title")

    def test_the_planned_steps_run(self):
        project = long_talk(seconds=60, protected=None).project
        project.clips[0].subject_mask = dict(MASK)
        editor = Editor(project)
        brief = edit_brief.build_brief(project, parse_instruction(""))
        playbook = edit_compile.load_playbook("motion_graphics")
        made = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook))
        behind = [step for step in made.steps if step.cmd == edit_compile.BEHIND]
        self.assertTrue(behind)
        auto_plan.dry_run(editor.project, behind, {})
        self.assertEqual([(step.cmd, step.error) for step in behind if step.error], [])


def moves_talk(seconds=60):
    """A vertical talk whose sentences ask a question, count a list and turn to the next point."""
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    lines = ["Do you know what patience means?", "Patience, prayer, trust and hope carry us.",
             "Second, think of a farmer and his seed.", "He waits for many months.", "And still he works every day.",
             "That is the lesson for all of us."]
    cues, words = [], []
    for index, at in enumerate(range(0, seconds * 1000 - 3500, 4000)):
        text = lines[index % len(lines)]
        cues.append([at, at + 3500, text])
        step = 3500 // len(text.split())
        words += [[at + n * step, at + (n + 1) * step - 50, word] for n, word in enumerate(text.split())]
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", seconds * 1000, True, True, 1080, 1920, 30.0,
                    transcript=cues, transcript_words=words)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
    return editor


class TalkingHeadMoveTests(unittest.TestCase):
    """The training style's moves where the talk calls for them: a question -> a message bubble; a spoken list -> a
    checklist card; a chapter turn -> the speaker layout (else the grid stage); the thing named -> a photo card; the
    one key word -> a line drawn under it."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import command_catalog
        command_catalog.install_commands()

    def made(self, editor, said, playbook=None):
        import dataclasses
        project = editor.project
        brief = edit_brief.build_brief(project, parse_instruction("edit like my training videos"))
        playbook = playbook or edit_compile.load_playbook("talking_head_motion_short")
        choices = edit_compile.default_choices(brief, playbook)
        wanted = [moment.id for moment in brief.moments if any(moment.text.startswith(text) for text in said)]
        self.assertTrue(wanted, [moment.text for moment in brief.moments])
        choices = dataclasses.replace(choices, emphasis=wanted, moves={})
        with mock.patch.object(edit_compile, "installed_assets", return_value=Everything({"x"})):
            return brief, edit_compile.compile_plan(project, brief, playbook, choices)

    def test_a_question_and_a_list_become_a_bubble_and_a_checklist(self):
        _brief, made = self.made(moves_talk(), ["Do you know", "Patience, prayer"])
        overlays = [step.args for step in made.steps if step.cmd == edit_compile.OVERLAY]
        # The question in a message bubble only repeated the captions' words (2 Dec 2026): left out; the spoken
        # list still becomes a checklist (a designed card, not the words again).
        self.assertFalse([args for args in overlays if args["preset"] == "message_bubble"])
        card = next(args for args in overlays if args["preset"] == "info_card")
        self.assertEqual(card["mode"], "checklist")
        self.assertEqual(card["items"], ["Patience", "prayer", "trust", "hope carry us"])
        for args in (card,):
            self.assertTrue(0 <= args["x"] <= 1 and 0 <= args["y"] <= 1, args)
        self.assertEqual(edit_compile._list_items("He waits for many months."), [])

    def test_a_chapter_turn_moves_the_speaker_and_the_plan_runs(self):
        editor = moves_talk()
        brief, made = self.made(editor, ["Second, think"])
        layouts = [step for step in made.steps if step.cmd == edit_compile.LAYOUT]
        self.assertTrue(layouts, made.notes)
        turns = [moment for moment in brief.moments if moment.text.startswith("Second, think")]
        for step in layouts:
            self.assertEqual(step.args["clip_id"], editor.project.clips[0].id)
            self.assertTrue(any(moment.start_ms <= step.args["start_ms"] < moment.end_ms for moment in turns),
                            step.args)
        self.assertEqual([step.args["layout"] for step in layouts][:2], ["speaker_circle", "speaker_bottom"][
            :len(layouts)], "A vertical talk: the circle, then the speaker at the bottom")
        self.assertLessEqual(len(layouts), 2, "At most two a Short")
        first_cut = next((index for index, step in enumerate(made.steps) if step.cmd == "timeline.extract_many"),
                         len(made.steps))
        self.assertTrue(all(made.steps.index(step) < first_cut for step in layouts), "Made before the cuts")
        steps = [step for step in made.steps if "asset_id" not in step.args]  # No library icons in a test.
        auto_plan.dry_run(editor.project, steps, {})
        self.assertEqual([(step.cmd, step.error) for step in steps if step.error], [])
        self.assertTrue(edit_compile.CHAPTER_TURN.match("doosri baat yeh hai"))
        self.assertIsNone(edit_compile.CHAPTER_TURN.match("He waits for many months."))

    def test_a_turn_with_a_cold_open_gets_the_stage_instead(self):
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        slots = [edit_compile.Slot("chapter", 4000, 6500, words={"": "Second"})]
        notes = []
        steps = edit_compile.speaker_layout_steps(moves_talk().project, slots, [], 2000, {}, [], "", notes)
        self.assertEqual(steps, [])
        self.assertEqual(slots[0].move, "card_scene", "The grid stage instead")
        self.assertIn("card_scene", playbook["overlay_presets"])
        self.assertEqual(edit_compile.unmap(edit_compile.remap(9000, [(2000, 3000)]), [(2000, 3000)]), 9000)

    def test_the_thing_named_on_a_photo_card_and_a_line_under_the_key_word(self):
        editor = moves_talk()
        picture = Source(uuid.uuid4().hex, "waiting_months.jpg", "waiting_months.jpg", "Image", 5000, True, False,
                         800, 600, 0.0)
        editor.add_source(picture)
        moment = edit_brief.Moment("m1", 12000, 15500, text="He waits for many months.", keywords=["months."])
        self.assertEqual(edit_compile._named_picture(editor.project, moment), (picture.id, "months"))
        self.assertIsNone(edit_compile._named_picture(editor.project, edit_brief.Moment("m2", 0, 1, keywords=["day"])))
        _brief, made = self.made(editor, ["He waits"])
        photos = [step.args for step in made.steps if step.cmd == edit_compile.OVERLAY
                  and step.args["preset"] == "photo_card"]
        self.assertTrue(photos, [slot.move for slot in made.slots])
        for args in photos:
            self.assertEqual((args["image"], args["text"]), (picture.id, "months"))
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        slot = edit_compile.Slot("emphasis_word", 3000, 5400, words={"": "PATIENCE"})
        pop = auto_plan.Step(edit_compile.OVERLAY, {"preset": "text_pop", "text": "PATIENCE", "x": 0.5, "y": 0.2,
                                                    "start_ms": 3000, "duration_ms": 2400}, "", 0.8)
        line = edit_compile._underline_step(slot, pop, playbook)
        self.assertEqual((line.args["preset"], line.args["y"], line.args["start_ms"]), ("drawn_underline", 0.25, 3300))
        self.assertIsNone(edit_compile._underline_step(edit_compile.Slot("word_pop", 3000, 5400), pop, playbook))


ENGINEER = ["My work is to plan repairs of old buildings, installing a generator for the test stands.",
            "Simple repairs to existing buildings, roof replacements, new test facilities and more.",
            "I take a great deal of joy in solving problems.", "We plan each project from start to completion.",
            "The rocket engine test needs 300 tons of steel.", "Successful projects keep the whole team proud."]


def landscape_talk_in_vertical(seconds=30):
    """The live test's case: a 1920x1080 talking head in a 1080x1920 sequence, fitted (a band with black)."""
    editor = Editor(Project.new("Engineer"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    cues, words = [], []
    for index, at in enumerate(range(0, seconds * 1000 - 4500, 5000)):
        text = ENGINEER[index % len(ENGINEER)]
        cues.append([at, at + 4500, text])
        step = 4500 // len(text.split())
        words += [[at + n * step, at + (n + 1) * step - 50, word] for n, word in enumerate(text.split())]
    source = Source(uuid.uuid4().hex, "engineer.mp4", "engineer.mp4", "Video", seconds * 1000, True, True, 1920,
                    1080, 30.0, transcript=cues, transcript_words=words)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=seconds * 1000)
    return editor


class FaceStore:
    """A vision store stand-in: one face at ``x`` (source pixels) until ``moved_at`` ms, then at ``later_x``."""

    def __init__(self, x=1300, later_x=500, moved_at=10000):
        self.x, self.later_x, self.moved_at = x, later_x, moved_at

    def available(self):
        return True

    def faces(self, path, times, cancel=None):
        return {}

    def faces_near(self, path, source_ms, cancel=None):
        x = self.x if source_ms < self.moved_at else self.later_x
        return [(x - 120, 200, 240, 300, 0.9)]


class RealFootageTests(unittest.TestCase):
    """The coordinator's live run of 16 Nov (the training style on a real 60 s NASA talking head): the landscape
    talk sat as a thin band in the vertical frame, the third caption line was cut off, the graphics were an Islamic
    phrase list and generic icons on an engineering talk, and the opening title was tiny."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        import command_catalog
        command_catalog.install_commands()

    def test_a_landscape_talk_fills_the_vertical_frame_and_follows_the_face(self):
        import tracking
        editor = landscape_talk_in_vertical()
        project = editor.project
        steps = edit_compile.fill_frame(project, FaceStore())
        self.assertEqual([step.cmd for step in steps], ["clip.reframe"])
        values = steps[0].args["values"]
        scale = tracking.fill_scale(project, project.sources[0])
        self.assertAlmostEqual(values["scale"][0][1], scale, places=3)
        self.assertGreater(scale, 3.0, "16:9 grows to fill 9:16")
        pans = dict((time, value) for time, value in values["x"])
        _left, _top, rate = tracking.fitted_rect(project, project.sources[0])
        room = (1920 * rate * scale - 1080) / 2
        self.assertTrue(all(abs(value) <= room + 0.1 for value in pans.values()), "The picture always covers")
        early, late = pans[min(pans)], pans[max(pans)]
        self.assertLess(early, 0, "A face right of the middle: the picture moves left")
        self.assertGreater(late, 0, "It follows the face to the left")
        editor.reframe_clip(steps[0].args["clip_id"], values)
        clip = editor.project.clips[0]
        self.assertTrue(edit_compile._owner_framed(clip))
        self.assertEqual(edit_compile.fill_frame(editor.project, FaceStore()), [], "Framed once only")
        centred = edit_compile.fill_frame(project, None)[0].args["values"]
        self.assertEqual(centred["x"], [[0, 0.0]], "Without the face model: filled and centred")
        self.assertEqual(edit_compile.fill_frame(long_talk(seconds=20, protected=None).project, FaceStore()), [],
                         "A landscape frame stays as it is")

    def test_the_brain_picks_ready_animations_by_what_is_said(self):
        """Phase 4.1 (fix prompt): the brain reached about 10 of 45 presets by fixed moves. With the "preset" move
        it offers any registry preset that fits the moment's words (preset_registry.choose) and fills it from them:
        the list moment gets a list preset with its own items; no preset is dropped unfilled."""
        editor = landscape_talk_in_vertical()
        brief = edit_brief.build_brief(editor.project, parse_instruction("training style"))
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        playbook["moves"] = sorted(set(playbook["moves"]) | {"preset"})
        with mock.patch.object(edit_compile, "installed_assets", return_value=Everything({"x"})):
            made = edit_compile.compile_plan(editor.project, brief, playbook,
                                             edit_compile.default_choices(brief, playbook), islamic=False)
        picked = [step for step in made.steps if "preset registry" in step.reason]
        self.assertTrue(picked, "registry presets are placed")
        listed = next(step for step in picked if step.args.get("items"))
        self.assertIn("roof replacements", listed.args["items"], "filled from the moment's own words")
        self.assertFalse([note for note in made.notes if "could not be filled" in note or "was left out" in note])
        self.assertEqual(len({step.args.get("preset") for step in picked}), len(picked), "no preset twice")

    def test_a_short_from_landscape_footage_follows_the_face(self):
        """Architecture audit (17 Nov 2026): plan_base gives a Short's clips the centred fill (_fill_vertical) first,
        and fill_frame skipped every clip with a Transform - the Short stayed centre-cropped. Now the centred fill
        still gets the face-following reframe; a Transform the owner set keeps its framing."""
        editor = Editor(Project.new("Landscape talk"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 30000, True, True, 1920, 1080, 30.0)
        clip_id = editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=30000)
        base = auto_plan.plan_base(editor.project, "daily_short")
        self.assertEqual((base.width, base.height), auto_plan.SHORT_FRAME)
        self.assertFalse(edit_compile._owner_framed(base.clip(clip_id), base), "the centred fill is not framing")
        steps = edit_compile.fill_frame(base, FaceStore())
        self.assertEqual([step.cmd for step in steps], ["clip.reframe"])
        pans = dict((time, value) for time, value in steps[0].args["values"]["x"])
        self.assertLess(pans[min(pans)], 0, "a face right of the middle: the picture moves left")
        self.assertGreater(pans[max(pans)], 0, "and follows it to the left")
        scratch = Editor(base)
        scratch.reframe_clip(clip_id, steps[0].args["values"])
        self.assertTrue(scratch.project.clip(clip_id).effects[0].keyframes.get("x"), "the pan is keyed")
        owner = Editor(base)
        owner.update_effect(clip_id, owner.project.clip(clip_id).effects[0].id, {"scale": 2.0, "x": 120.0})
        self.assertEqual(edit_compile.fill_frame(owner.project, FaceStore()), [], "the owner's framing stays")

    def test_planning_downloads_nothing_unless_asked(self):
        """The owner's rule (offline first; architecture audit, 17 Nov 2026): a plan never fetches motion assets from
        the internet by itself - Context.fetch_assets is off unless a caller turns it on."""
        editor = landscape_talk_in_vertical()
        ctx = Context(rules=[], placeholders={}, known=None, playbook="auto",
                      instruction=parse_instruction("talking head motion short in my training style"))
        with mock.patch.object(agent_runtime, "prefetch_assets", return_value=[]) as fetched:
            agent_runtime.run(None, editor.project, "polish", ctx)
        fetched.assert_not_called()
        ctx.fetch_assets = True
        with mock.patch.object(agent_runtime, "prefetch_assets", return_value=[]) as fetched:
            agent_runtime.run(None, editor.project, "polish", ctx)
        fetched.assert_called_once()

    def test_the_plan_starts_with_the_fill_and_measures_the_filled_frame(self):
        editor = landscape_talk_in_vertical()
        ctx = Context(rules=[], placeholders={}, known=None, playbook="auto", fetch_assets=False,
                      instruction=parse_instruction("talking head motion short in my training style"))
        plan, _trace = agent_runtime.run(None, editor.project, "polish", ctx)
        self.assertEqual(plan.steps[0].cmd, "clip.reframe")
        self.assertEqual([step.error for step in plan.steps if step.error and step.cmd == "clip.reframe"], [])
        auto_plan.apply_plan(editor, plan, [index for index, step in enumerate(plan.steps) if not step.error])
        import tracking
        transform = next(effect for effect in editor.project.clips[0].effects if effect.kind == "transform")
        self.assertAlmostEqual(transform.params["scale"], tracking.fill_scale(editor.project,
                                                                             editor.project.sources[0]), places=3)

    def test_captions_always_fit_two_lines_inside_the_frame(self):
        editor = landscape_talk_in_vertical()
        brief = edit_brief.build_brief(editor.project, parse_instruction("training style"))
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        made = edit_compile.compile_plan(editor.project, brief, playbook, edit_compile.default_choices(brief, playbook))
        step = next(step for step in made.steps if step.cmd == "captions.insert_template")
        graphic = step.args["payload"]["graphic"]
        per_line = edit_compile.caption_line_chars(step.args["payload"])
        self.assertLessEqual(per_line, int(graphic["width"] / (0.58 * graphic["font_size"])))
        for _start, _end, text in step.args["cues"]:
            self.assertLessEqual(edit_compile.caption_lines(text, per_line), 2, text)
        self.assertGreaterEqual(graphic["height"], 2.7 * graphic["font_size"] - 0.1, "Two lines fit the box")
        self.assertLessEqual(graphic["y"] + graphic["height"], 0.78 * 1920 + 0.1, "Above the buttons")
        self.assertEqual(edit_compile.caption_lines("buildings, installing a generator", 13), 3)

    def test_the_graphics_come_from_this_talk_and_the_title_is_big(self):
        editor = landscape_talk_in_vertical()
        brief = edit_brief.build_brief(editor.project, parse_instruction("training style"))
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        with mock.patch.object(edit_compile, "installed_assets", return_value=Everything({"x"})):
            made = edit_compile.compile_plan(editor.project, brief, playbook,
                                             edit_compile.default_choices(brief, playbook), islamic=False)
        said = " ".join(ENGINEER).lower()
        shown = [text for slot in made.slots for text in slot.words.values() if text]
        self.assertTrue(shown)
        for text in shown:
            self.assertTrue(all(word.lower() in said for word in text.replace("|", " ").split()), text)
        moves = [slot.move for slot in made.slots]
        self.assertNotIn("lower_third", moves, "No 'Key point' label")
        self.assertNotIn("closing_line", moves, "No 'Share it with your family'")
        self.assertNotIn("accent", moves, "No sparkles as filler")
        for slot in [item for item in made.slots if item.move == "icon_accent"]:
            moment = brief.moment(slot.moment)
            self.assertTrue(moment is not None and slot.icon in moment.icons, "Icons by the sentence's topic")
        title = next(step.args for step in made.steps if step.cmd == edit_compile.OVERLAY
                     and step.args.get("size") == 0.12)
        self.assertEqual(title["preset"], "text_pop")
        self.assertLessEqual(title["y"], 0.2)
        self.assertTrue(2 <= len(title["text"].split()) <= 5, title)
        islamic = edit_compile.talk_choices(brief, playbook, edit_compile.default_choices(brief, playbook), True)
        self.assertEqual(islamic.title, {"ur": "ایک سبق", "en": "One lesson"}, "An Islamic video keeps its bank")
        self.assertEqual(edit_compile.headline(edit_brief.Moment(
            "m", 0, 1, text="It means to hold on when it is hard.", keywords=["means", "hold"])), "hold on")


class ResumeWordsTests(unittest.TestCase):
    """A resumed Complete Edit plans with the words it started with (they are kept beside its journal job)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_resumed_complete_edit_keeps_the_words(self):
        import auto_edit_window
        import main_window
        folder = Path(tempfile.mkdtemp(prefix="cutroom-brain-resume-"))
        window = main_window.MainWindow(data_dir=folder / "appdata", offer_recovery=False)
        window._error = mock.Mock()
        try:
            window.editor.reset(picture_project().project, saved=True)
            controller = window.auto_edit
            controller.settings.choose("plan", "ollama", "qwen3:4b")

            def ask(parent, summary=None, *, hide=None, start=None):
                return auto_edit_ui.FinishChoice("preview", "motion graphics, warm")
            with mock.patch.object(auto_edit_ui, "ask_finish_choice", ask), \
                    mock.patch.object(controller, "_complete_analysis"):
                controller.complete_edit("polish")
            job = controller.journal.jobs()[0]
            controller._instruction = None  # As after a restart.
            with mock.patch.object(auto_edit_window, "ask_resume", return_value="resume"), \
                    mock.patch.object(controller, "_complete_analysis") as analysis:
                controller.resume_complete_edit(job)
            analysis.assert_called_once()
            self.assertEqual((controller._instruction.text, controller._instruction.style),
                             ("motion graphics, warm", "motion_graphics"))
            controller._instruction = None
            self.assertIsNone(controller._saved_instruction(mock.Mock(id="no-such-job")))
        finally:
            window.editor.mark_saved()
            window.close()
            window.deleteLater()
            self.app.processEvents()


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_complete_edit_plans_by_short_closed_questions(self):
        editor = picture_project()
        model = Model({"why": "The second part is warm.", "message": "A warm morning.", "hook": "M2",
                       "emphasis": ["M3"], "icons": [{"moment": "M3", "icon": "home"}],
                       "title": {"ur": "صبح کی خوشی", "en": "Morning joy"},
                       "closing": {"ur": "الحمدللہ", "en": "Alhamdulillah"}})
        ctx = Context(rules=[], placeholders={}, known=None, playbook="auto",
                      instruction=parse_instruction("motion graphics, warm"), languages=["ur", "en"],
                      brain_planner="choose")
        # The model looks at frames of this picture video (17 Nov 2026: a plan that neither hears nor sees the video
        # adds no titles - BlindPlanTests).
        with mock.patch.object(agent_runtime, "_recipe_pictures", return_value=([(1000, Path("f.jpg"))], "")):
            plan, trace = agent_runtime.run(model, editor.project, "polish", ctx)
        self.assertEqual(len(model.prompts), 1, "One short question; the words were all read by rules")
        self.assertEqual(model.systems[0], edit_compile.SYSTEM)
        self.assertIn("Style: Motion-Graphics Edit", model.prompts[0])
        self.assertIn("M2", model.schemas[0]["properties"]["hook"]["enum"])
        cmds = [step.cmd for step in plan.steps]
        self.assertIn("title.insert_motion", cmds)
        self.assertTrue(any("صبح کی خوشی" in step.reason for step in plan.steps))
        self.assertTrue(any("Glowing home icon" in step.reason for step in plan.steps))
        self.assertEqual([step.error for step in plan.steps if step.error], [])
        self.assertIn("Cutroom will make a Motion-Graphics Edit", plan.notes[0])
        self.assertIn("The edit brief", [step.title for step in trace.steps])

    def test_a_failing_model_still_gives_the_playbook_s_edit(self):
        editor = picture_project()
        ctx = Context(rules=[], placeholders={}, known=None, playbook="auto", instruction=Instruction())
        with mock.patch.object(agent_runtime, "_recipe_pictures", return_value=([(1000, Path("f.jpg"))], "")):
            plan, _trace = agent_runtime.run(Model(fail=True), editor.project, "polish", ctx)
        self.assertTrue(any(step.cmd == "title.insert_motion" for step in plan.steps))
        self.assertTrue(any("the model did not answer" in note for note in plan.notes), plan.notes)

    def test_the_planner_is_a_small_switch(self):
        model = Model({"outline": "Open on M2 (the warmest), build with M3, close on M1."},
                      {"why": "As outlined.", "hook": "M2"})
        ctx = Context(rules=[], placeholders={}, known=None, playbook="auto", instruction=Instruction())
        self.assertEqual(ctx.brain_planner, "outline", "VALIDATE-M: C is the default")
        plan, _trace = agent_runtime.run(model, picture_project().project, "polish", ctx)
        self.assertEqual(model.systems, [edit_compile.OUTLINE_SYSTEM, edit_compile.SYSTEM])
        self.assertEqual(list(model.schemas[0]["properties"]), ["outline"])
        self.assertIn("Your story outline: Open on M2 (the warmest)", model.prompts[1])
        self.assertTrue(plan.steps)
        single = Model({"why": "x", "hook": "M2"})
        agent_runtime.run(single, picture_project().project, "polish",
                          Context(rules=[], placeholders={}, known=None, playbook="auto", instruction=Instruction(),
                                  brain_planner="choose"))
        self.assertEqual(single.systems, [edit_compile.SYSTEM], "B: the closed questions only")


class ValidateFixTests(unittest.TestCase):
    """The compiler bugs VALIDATE-M found on the owner's PC (15 November 2026); each test fails on the old code."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def compiled(self, editor, words, style="", goal="", handle=150):
        brief = edit_brief.build_brief(editor.project, parse_instruction(words))
        playbook = edit_compile.load_playbook(style or brief.style)
        choices = edit_compile.default_choices(brief, playbook)
        made = edit_compile.compile_plan(editor.project, brief, playbook, choices, languages=["ur", "en"],
                                         handle_ms=handle, goal=goal, instruction=brief.instruction)
        return brief, choices, made

    def test_cut_edges_keep_the_rule_s_handle_beside_every_word(self):
        for handle in (150, 300):
            _brief, _choices, made = self.compiled(talk_project(), "motion graphics for Shorts", handle=handle)
            gap = next((start, end) for start, end in made.removed if 39000 <= start < 43000)
            self.assertGreaterEqual(gap[0], 39500 + handle, (handle, gap))
            self.assertLessEqual(gap[1], 43000 - handle, (handle, gap))
        self.assertEqual(agent_runtime._cut_handle([]), 150)
        rule = mock.Mock(active=True, action={"check": "cut_inside_word", "handle_ms": 220})
        self.assertEqual(agent_runtime._cut_handle([rule]), 220)

    def test_the_hook_first_is_whole_sentences_and_all_or_nothing(self):
        editor = talk_project()
        brief = edit_brief.build_brief(editor.project, parse_instruction("motion graphics for Shorts"))
        playbook = edit_compile.load_playbook("motion_graphics")  # A talk Short now defaults to the training style
        choices = edit_compile.default_choices(brief, playbook)
        choices.hook = next(item.id for item in sorted(brief.moments, key=lambda item: item.start_ms)
                            if item.start_ms >= 4000)
        made = edit_compile.compile_plan(editor.project, brief, playbook, choices, handle_ms=150)
        self.assertIsNotNone(made.cold_open, made.notes)
        hook = brief.moment(choices.hook)
        _source, first, last, since = made.cold_open
        self.assertLessEqual(first, hook.start_ms - 150 + 1, "Starts before the first word, with the handle")
        self.assertGreaterEqual(last, hook.end_ms, "Ends after the last word: never a round second inside one")
        self.assertNotEqual(last - first, 2000)
        self.assertEqual(since, first)
        self.assertEqual(len(made.groups), 1)
        self.assertEqual([made.steps[index].cmd for index in made.groups[0]],
                         ["media.set_range", "clip.insert", "media.set_range"])
        steps = [auto_plan.Step("media.set_range", {}), auto_plan.Step("clip.insert", {}, error="a word is cut"),
                 auto_plan.Step("media.set_range", {})]
        notes = agent_runtime._whole_groups(steps, [[0, 1, 2]])
        self.assertTrue(all(step.error for step in steps), "All or nothing")
        self.assertIn("a word is cut", notes[0])

    def test_no_fix_names_a_clip_of_the_draft_only(self):
        project = picture_project().project
        stale = agent_runtime.own_fix({"cmd": "clip.transform", "args": {"clip_id": "made-on-the-copy",
                                                                          "values": {"x": 1.0}},
                                       "reason": "move it off the face", "rule_id": "r"})
        trace = agent_runtime.Trace("t", "polish")
        trace._t0 = 0.0
        with mock.patch.object(agent_runtime, "self_fix", return_value=([stale], [{"rule_id": "r"}], [], 1, {})):
            plan = agent_runtime._hand_over(project, None, "polish", "", [], [], result=None, problems=[],
                                            seen_ctx={}, ctx=Context(rules=[]), limits=agent_runtime.Limits(),
                                            trace=trace, rounds=0, tokens=0, outcome="ready", paused=[0.0],
                                            clock=lambda: 0.0)
        self.assertEqual([step.cmd for step in plan.steps], [])
        self.assertTrue(any("named a clip of the draft only" in note for note in plan.notes), plan.notes)

    def test_simple_captions_make_captions_first(self):
        editor = talk_project()
        _brief, _choices, made = self.compiled(editor, "simple captions")
        cmds = [step.cmd for step in made.steps]
        self.assertIn("captions.insert_template", cmds)
        self.assertLess(cmds.index("captions.insert_template"), cmds.index("captions.apply_style"),
                        "The caption style (which marks the key words) after the captions")
        self.assertNotIn("title.insert_motion", cmds, "Simple: no motion graphics")
        cues = next(step for step in made.steps if step.cmd == "captions.insert_template").args["cues"]
        cold = (made.cold_open[2] - made.cold_open[1]) if made.cold_open else 0
        low, high = (edit_compile.remap(20000, made.removed, cold), edit_compile.remap(28000, made.removed, cold))
        for start, end, _text in cues:  # Captions are made on the final timing (after the cuts).
            self.assertFalse(start < high and low < end, "No caption over the recitation")
        auto_plan.dry_run(editor.project, made.steps, {})
        self.assertEqual([(step.cmd, step.error) for step in made.steps if step.error], [])
        picture = self.compiled(picture_project(), "simple captions")[2]
        self.assertNotIn("captions.emphasise", [step.cmd for step in picture.steps], "No captions: no emphasis")

    def test_nothing_any_move_places_lands_on_a_protected_range(self):
        def over_recitation(project, slot, context):
            return [auto_plan.Step("callout.insert", {"label": "x", "x": 10.0, "y": 10.0, "start_ms": 21000,
                                                      "duration_ms": 2000}, "A star over the verse")]
        edit_compile.register_move("icon_accent", over_recitation)
        try:
            _brief, _choices, made = self.compiled(talk_project(), "motion graphics")
        finally:
            edit_compile.register_move("icon_accent", None)
        cold = (made.cold_open[2] - made.cold_open[1]) if made.cold_open else 0
        low, high = (edit_compile.remap(20000, made.removed, cold), edit_compile.remap(28000, made.removed, cold))
        for step in made.steps:
            span = edit_compile._span(step)
            if span is not None:
                self.assertFalse(span[0] < high and low < span[1], step.reason)
        protected = [(low, high)]
        kept = edit_compile._guard([auto_plan.Step("callout.insert", {"start_ms": low + 100, "duration_ms": 900}, "x"),
                                    auto_plan.Step("callout.insert", {"start_ms": high + 10, "duration_ms": 900}, "y")],
                                   protected, [])
        self.assertEqual([step.reason for step in kept], ["y"])

    def test_the_cold_open_shows_the_hook_s_faces(self):
        faces = {12000: [(400, 300, 200, 200)], 500: [(10, 10, 50, 50)]}
        shifted = edit_compile._shifted_faces(faces, {"removed": [], "cold_ms": 2000, "cold_from": 11500})
        self.assertIn(500, shifted, "The hook's face (at 12.0 s) is seen in the cold open at 0.5 s")
        self.assertIn((400, 300, 200, 200), shifted[500])
        heads = edit_compile._near_heads({3000: [(400, 300, 200, 200)]}, 0, 2000)
        self.assertTrue(heads, "A face 1 s after a title's end still counts")

    def test_words_on_screen_are_checked_against_the_dictionaries_only(self):
        project = talk_project().project
        source = project.sources[0]
        source.transcript = [[0, 3000, "طالیم نظمدوں"]]
        self.assertEqual(polish_recipe.check_text("طالیم نظمدوں", "ur", project=project), "",
                         "The transcript's own words count as known when asked with the project")
        slot = edit_compile.Slot("emphasis_word", 0, 2000, words={"": "طالیم نظمدوں"})
        self.assertEqual(edit_compile._check_words(slot, ["ur"], project), {}, "Never on screen")

    def test_layouts_rotate_and_a_silent_video_shows_its_title_at_once(self):
        editor = talk_project()
        _brief, _choices, made = self.compiled(editor, "motion graphics")
        moves = [slot.move for slot in made.slots if slot.moment and slot.move not in ("title", "closing_line")]
        repeats = sum(1 for first, second in zip(moves, moves[1:]) if first == second)
        self.assertLessEqual(repeats, max(0, len(moves) - 2), moves)
        playbook = edit_compile.load_playbook("motion_graphics")
        playbook["moves"] = [move for move in playbook["moves"] if move != "hook_first"]
        picture = picture_project()
        brief = edit_brief.build_brief(picture.project, parse_instruction("motion graphics"))
        choices = edit_compile.default_choices(brief, playbook)
        choices.hook = next(item.id for item in brief.moments if item.start_ms >= 3000)
        made = edit_compile.compile_plan(picture.project, brief, playbook, choices)
        title = next(slot for slot in made.slots if slot.move == "title")
        self.assertEqual(title.start_ms, 0, "No speech: the title is on the first frame (the hook check)")

    def test_a_graphic_move_never_changes_the_footage_clip(self):
        import command_catalog
        import command_layer
        command_catalog.install_commands()
        spec = command_layer.CommandSpec(
            "overlay.tint_clip", "overlay_tint_clip_test", "Tint", "Tint a clip.", "A clip should be tinted.",
            (command_layer.Param("clip_id", "str"), command_layer.Param("start_ms", "int", False, 0)), "",
            goals=("graphics",))
        command_layer.register(spec)
        try:
            editor = talk_project()
            brief = edit_brief.build_brief(editor.project, parse_instruction("motion graphics"))
            playbook = edit_compile.load_playbook("motion_graphics")
            options = edit_compile.moment_options(editor.project, brief, playbook,
                                                  edit_compile.families_for(playbook, brief.instruction))
        finally:
            command_layer.unregister("overlay.tint_clip")
        offered = {move for moves in options.values() for move in moves}
        self.assertTrue(offered)
        self.assertNotIn("overlay.tint_clip", offered)
        self.assertNotIn("effect.draw_on", offered, "Its reveal on the footage made black frames (owner's clip)")
        self.assertNotIn("captions.add", offered, "Captions come from the captions pass, in the safe look")
        self.assertNotIn(edit_compile.OVERLAY, offered, "Offered as Cutroom's own moves, placed off faces")

    def test_prefilled_places_follow_the_command_s_own_range(self):
        import command_layer
        spec = command_layer.CommandSpec(
            "overlay.dot", "overlay_dot_test", "Dot", "A dot.", "A dot.",
            (command_layer.Param("x", "float", True, None, 0.0, 1.0), command_layer.Param("y", "float", True, None,
                                                                                         0.0, 1.0),
             command_layer.Param("duration_ms", "int", False, 1000, 0, 1500)), "", goals=("graphics",))
        slot = edit_compile.Slot("overlay.dot", 1000, 4000)
        args = edit_compile.prefill(spec, picture_project().project, slot)
        self.assertTrue(0 <= args["x"] <= 1 and 0 <= args["y"] <= 1, args)
        self.assertEqual(args["duration_ms"], 1500, "Kept inside the command's own maximum")
        glow = command_layer.CommandSpec(
            "overlay.glow_test", "overlay_glow_test", "Glow", "A glowing asset.", "An icon should glow.",
            (command_layer.Param("asset_id", "str", False, ""), command_layer.Param("start_ms", "int", False, 0)),
            "", goals=("graphics",))
        slot = edit_compile.Slot("overlay.glow_test", 1000, 3000, asset="tabler:heart")
        self.assertEqual(edit_compile.prefill(glow, picture_project().project, slot)["asset_id"], "tabler:heart",
                         "The asset the model chose (VALIDATE: the overlay needed an asset_id)")

    def test_a_short_keeps_only_its_passage(self):
        editor = talk_project()
        brief, _choices, made = self.compiled(editor, "make a short", goal="daily_short")
        if not made.removed:
            self.skipTest("no passage in this fixture")
        for start, end in made.removed:
            self.assertFalse(20000 < start < 28000 or 20000 < end < 28000, "The recitation whole or out, never cut")
        self.assertIsNone(made.cold_open, "A Short opens on its passage")

class StartQuestionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_start_question_carries_the_words_and_says_them_back(self):
        dialog = auto_edit_ui.FinishChoiceDialog()
        self.assertEqual(dialog.instruction_said.text(), auto_edit_ui.INSTRUCTION_EMPTY)
        dialog.instruction.setText("motion graphics for Shorts")
        self.assertEqual(dialog.instruction_said.text(),
                         "Cutroom will make a Motion-Graphics Edit for Shorts (vertical): many motion graphics.")
        dialog.choice_buttons["preview"].click()
        self.assertEqual(dialog.choice, "preview")
        self.assertEqual(dialog.choice.instruction, "motion graphics for Shorts")
        dialog.deleteLater()

        def answer(self_dialog):
            self_dialog.instruction.setText("  warm   family ")
            self_dialog.choice_buttons["export"].click()
            return 1
        with mock.patch.object(auto_edit_ui.FinishChoiceDialog, "exec", answer):
            chosen = auto_edit_ui.ask_finish_choice(None)
        self.assertEqual((chosen, chosen.instruction), ("export", "warm family"))

    def test_complete_edit_hands_the_words_to_the_plan(self):
        import auto_edit_window
        controller = mock.Mock(spec=auto_edit_window.AutoEditController)
        controller.window = mock.Mock()
        controller.window.editor.project = picture_project().project
        uses = auto_edit_window.AutoEditController.uses_brain
        self.assertTrue(uses(controller, "polish", Instruction()))
        self.assertFalse(uses(controller, "polish", None), "Plan an Edit with AI keeps its own planner")
        self.assertFalse(uses(controller, "documentary", parse_instruction("warm")))
        self.assertTrue(uses(controller, "captions", parse_instruction("warm")), "VALIDATE-M: through the brain")
        with mock.patch.object(auto_edit_window.AutoEditController, "BRAIN", False):
            controller.BRAIN = False
            self.assertFalse(uses(controller, "polish", Instruction()), "The old path stays one switch away")


if __name__ == "__main__":
    unittest.main()
