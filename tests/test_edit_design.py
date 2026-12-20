"""The edit design (edit_design.py; the owner's idea, 17 Nov 2026): the planning model - Claude (CLI) - designs the
whole edit in words first (the look, captions, colour, voice, which animations where), and the brain follows it."""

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
import edit_brief
import edit_design
from agent_runtime import Context
from edit_brief import parse_instruction
from project import Editor, Project, Source

WORDS = "is ku compleme edit karna ha, coloring, voice, aur animation etc"
DESIGN = {"explain": "A warm talking-head Short: clean voice, natural colour, captions with one key word, three "
                     "animations on the numbers and the question.",
          "style": "talking_head_motion_short", "graphics": "light", "energy": "medium", "mood": "warm",
          "captions": True, "colour": True, "voice_clean": True, "transitions": False,
          "title": "Eighteen years of patience",
          "animations": [{"at": "0:04", "words": "He was ill for eighteen years.", "kind": "time",
                          "piece": "moment.media_card", "why": "The years are the hook."},
                         {"at": "0:00", "words": "Do you know how many years he was ill?", "kind": "question",
                          "piece": "moment.paper_fall", "why": "It opens the story."},
                         {"at": "0:08", "words": "x", "kind": "fireworks", "piece": "moment.day_grid",
                          "why": "not a kind"}]}
TALK = ["Do you know how many years he was ill?", "He was ill for eighteen years.", "But he never complained.",
        "He kept his patience every single day.", "That is the lesson of patience for us."]


def talk():
    editor = Editor(Project.new("Talk"))
    editor.set_sequence_settings(width=1080, height=1920, fps=30)
    cues = [[n * 4000, n * 4000 + 3500, text] for n, text in enumerate(TALK)]
    words = [[start, end, text.split()[0]] for start, end, text in cues]
    source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 20000, True, True, 1080, 1920, 30.0,
                    transcript=cues, transcript_words=words)
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=20000)
    return editor


class Claude:
    """Claude (CLI) as the planner: it designs, then answers the closed choices with nothing (the defaults)."""
    id, model, supports_images, last_usage = "claude_cli", "opus", False, None

    def __init__(self):
        self.asked = []

    def complete_json(self, system, prompt, schema, **options):
        self.asked.append(prompt)
        return dict(DESIGN) if "explain" in schema.get("properties", {}) else {}


class DesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_answer_is_read_and_a_wrong_kind_left_out(self):
        design = edit_design.read(DESIGN)
        self.assertEqual(design.style, "talking_head_motion_short")
        self.assertEqual([(item["kind"], item["piece"]) for item in design.animations],
                         [("time", "moment.media_card"), ("question", "moment.paper_fall")])
        self.assertEqual(edit_design.read({**DESIGN, "animations": [dict(DESIGN["animations"][0],
                                                                       piece="overlay.text_pop")]}
                                          ).animations[0]["piece"], "", "only the owner's b1v03 pieces")
        self.assertIsNone(edit_design.read({"style": "nonsense"}))
        self.assertIsNone(edit_design.read(["not", "a", "dict"]))

    def test_the_design_becomes_the_owner_s_asks(self):
        reading = parse_instruction("make it nice")
        made = edit_design.apply(reading, edit_design.read({**DESIGN, "transitions": False, "captions": False}))
        self.assertEqual(made.style, "talking_head_motion_short")
        self.assertIn("color_grade", made.intents)
        self.assertIn("audio_cleanup", made.intents)
        self.assertIn("captions", made.avoid, "not wanted and not asked by him")
        own = edit_design.apply(parse_instruction("with captions"), edit_design.read({**DESIGN, "captions": False}))
        self.assertNotIn("captions", own.avoid, "his own words win")
        taught = parse_instruction("make it nice")
        taught.taught = "my style"
        taught.style = "calm_bayan"
        self.assertEqual(edit_design.apply(taught, edit_design.read(DESIGN)).style, "calm_bayan")

    def test_the_request_carries_his_words_what_is_said_and_what_is_shown(self):
        project = talk().project
        brief = edit_brief.build_brief(project, parse_instruction(WORDS))
        text = edit_design.request(parse_instruction(WORDS), brief, seen=["0:01 a man talks to the camera"],
                                   tools="Tools that fit: captions.insert_template")
        self.assertIn(WORDS, text)
        self.assertIn("a man talks to the camera", text)
        self.assertIn("captions.insert_template", text)
        self.assertIn("eighteen years", text, "what is said")
        plan = edit_design.plan_text(edit_design.read(DESIGN))
        self.assertIn("THE EDIT PLAN", plan)
        self.assertIn('moment.media_card on "He was ill for eighteen years."', plan)

    def test_the_request_forbids_asking_the_owner_to_do_things(self):
        # 1 Dec 2026: the design told him to record a voice-over and add a nasheed to the Media Bin.
        project = talk().project
        brief = edit_brief.build_brief(project, parse_instruction(WORDS))
        text = edit_design.request(parse_instruction(WORDS), brief)
        self.assertIn("Never ask the owner to record, add, upload or choose anything", text)
        self.assertIn("Cutroom brings its own music and nasheed beds", text)

    def test_a_reference_the_owner_names_brings_its_measured_recipe(self):
        # The first natural edit of IMG_7188 (17 Nov 2026): "make this video exactly like the b1v03 sample" got 6
        # animations - the model had never seen b1v03; his approved edit like b1v03 had ten pieces on ten lines.
        project = talk().project
        named = parse_instruction("make this video exactly like the b1v03 sample")
        text = edit_design.request(named, edit_brief.build_brief(project, named))
        self.assertIn("THE REFERENCE EDIT THE OWNER NAMED (b1v03)", text)
        self.assertIn('"This is where businesses and clients trust" -> moment.notice_stack', text)
        self.assertIn("consistently", text, "its key words")
        # Its opening has no headline (edit 1 kept getting the fragment "LIFE AWAY WATCHING TUTORIALS", 17 Nov).
        self.assertIn("No headline title", text)
        self.assertIn("never a piece of a sentence", text)
        plain = parse_instruction(WORDS)
        self.assertNotIn("THE REFERENCE EDIT", edit_design.request(plain, edit_brief.build_brief(project, plain)))
        self.assertEqual(edit_design.reference_for("like B1V03 please")["id"], "b1v03")
        self.assertIsNone(edit_design.reference_for("make a short"))

    def test_claude_designs_first_and_the_brain_follows_the_design(self):
        import rules_engine
        folder = Path(tempfile.mkdtemp(prefix="cutroom-design-"))
        rules = rules_engine.RuleStore(folder / "vidu").effective(goal="polish", aspect="vertical")
        ctx = Context(rules=rules, placeholders={}, known=None, playbook="auto",
                      instruction=parse_instruction(WORDS))
        claude = Claude()
        plan, trace = agent_runtime.run(claude, talk().project, "polish", ctx)
        titles = [step for step in plan.steps if step.cmd in ("title.insert_motion", "graphic.insert_motion_overlay")
                  and "Eighteen years of patience" in json.dumps(step.args, ensure_ascii=False)]
        self.assertTrue(titles, "the design's own opening title, never a fragment of a line")
        self.assertTrue(any("THE OWNER'S WORDS" in prompt for prompt in claude.asked), "Claude designed first")
        decisions = trace.steps[0].decisions
        self.assertIn("Style: Talking-Head Motion Short", decisions)
        self.assertTrue(any(line.startswith("Edit design: A warm talking-head Short") for line in decisions))
        self.assertTrue(any("THE EDIT PLAN" in prompt for prompt in claude.asked[1:]),
                        "the closed choices follow the design")
        # The rule book from his 55 professional Shorts reaches Claude's design (the owner, 18 Nov 2026), with the
        # targets for this video's length; up to 20 animations, one picture for every idea.
        design_prompt = next(prompt for prompt in claude.asked if "THE OWNER'S WORDS" in prompt)
        self.assertIn("THE PROFESSIONAL RULE BOOK", design_prompt)
        self.assertIn("This 20 s video needs about 18 changes", design_prompt)
        self.assertIn("at most 20", design_prompt)
        self.assertEqual(edit_design.MAX_ANIMATIONS, 20)
        self.assertNotIn("THE PROFESSIONAL RULE BOOK", edit_design.request(parse_instruction(WORDS), edit_brief
                         .build_brief(talk().project, parse_instruction(WORDS))), "only when the runtime gives it")

    def test_the_editor_s_zooms_are_the_only_zooms(self):
        """The owner, 4 Dec 2026: "act like a professional editor - you decide what the edit needs, Vidu operates".
        The design names its punch-ins ("zooms"): Cutroom makes those, at the named word, and none of its own."""
        import auto_plan
        import edit_compile
        project = auto_plan.plan_base(talk().project, "polish")
        reading = parse_instruction(WORDS)
        brief = edit_brief.build_brief(project, reading)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        choices = edit_compile.default_choices(brief, playbook)

        def scales(made):
            return [(step, step.args["keyframes"]["scale"]) for step in made.steps
                    if step.cmd == "effect.apply_preset" and "scale" in (step.args.get("keyframes") or {})
                    and any(key["value"] > 1.0 for key in step.args["keyframes"]["scale"])]
        named = edit_design.read({**DESIGN, "zooms": [{"at": "0:08", "words": "But he never complained.",
                                                        "why": "the turn"}]})
        self.assertEqual(len(named.zooms), 1)
        made = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading, design=named)
        zoomed = scales(made)
        self.assertEqual(len(zoomed), 1, [step.reason for step, _keys in zoomed])
        first_in = min(key["time_ms"] for key in zoomed[0][1] if key["value"] > 1.0)
        self.assertTrue(7500 <= first_in <= 8000, ("in the pause before 'But'", first_in))
        none = edit_design.read({**DESIGN, "zooms": []})
        made = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading, design=none)
        self.assertEqual(scales(made), [], "a calm plan with no zooms gets none, not Cutroom's own")
        self.assertIsNone(edit_design.read(DESIGN).zooms, "no \"zooms\" named: Cutroom's own punch-ins")
        self.assertIn("zooms", edit_design.schema()["properties"])

    def test_the_brain_places_only_the_design_s_animations_at_their_lines(self):
        """The owner's IMG_7188 review (17 Nov 2026): with a design, the style still added a word pop every 3 s. Now
        the design's animations are the graphics: each at the line it names, as a ready piece of its kind."""
        import auto_plan
        import edit_compile
        project = auto_plan.plan_base(talk().project, "polish")
        reading = parse_instruction(WORDS)
        brief = edit_brief.build_brief(project, reading)
        design = edit_design.read(DESIGN)
        edit_design.apply(reading, design)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        choices = edit_compile.default_choices(brief, playbook)
        planned = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading, design=design)
        plain = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading)
        # The design's own pieces; besides them only the beat map's (2 Dec 2026: a stretch with nothing new gets a
        # piece for its words) - never the style's fixed rhythm.
        moves = [slot.move for slot in planned.slots if slot.reason.startswith("the plan:")]
        self.assertEqual(moves, ["preset", "preset"], [(slot.move, slot.start_ms) for slot in planned.slots])
        others = [slot for slot in planned.slots if slot.move not in ("title", "closing_line", "lower_third")
                  and not slot.reason.startswith("the plan:")]
        self.assertTrue(all(slot.reason == edit_compile.BEAT_REASON for slot in others),
                        [(slot.move, slot.reason) for slot in others])
        # The lines the design names (before the cuts), by piece; only the owner's b1v03 pieces.
        lines = {"moment.paper_fall": (0, 3500), "moment.media_card": (4000, 7500)}
        for slot in planned.slots:
            if slot.move == "preset" and slot.reason.startswith("the plan:"):
                piece = slot.asset.partition("#")[0]
                low, high = (edit_compile.remap(value, planned.removed, 0) for value in lines[piece])
                self.assertTrue(low <= slot.start_ms < high, (piece, slot.start_ms, low, high))
        self.assertNotIn("word_pop", [slot.move for slot in planned.slots])
        self.assertGreater(len(plain.slots), len(planned.slots), "without a design the style fills as before")
        self.assertEqual(edit_compile.design_time({"words": "", "at": "1:05"}, []), 65000)
        self.assertIsNone(edit_compile.design_time({"words": "never said", "at": ""}, [(0, 1000, "hello")]))

    def test_claude_may_ask_for_a_new_animation_and_it_is_made_placed_and_rendered(self):
        """The owner (17 Nov 2026): Vidu must also create new animations, fast and accurately (Remotion and Claude
        (CLI)): a line no ready piece pictures gets a new one, made by animation_maker and placed at its line."""
        import auto_plan
        import edit_compile
        self.assertNotIn("make", json.dumps(edit_design.schema()), "only when the planner can make one")
        made_schema = edit_design.schema(makes=True)["properties"]["animations"]["items"]
        self.assertIn("make", made_schema["required"])
        self.assertIn("", made_schema["properties"]["piece"]["enum"])
        reading = parse_instruction(WORDS)
        brief = edit_brief.build_brief(talk().project, reading)
        self.assertIn("a NEW animation", edit_design.request(reading, brief, makes=True))
        self.assertNotIn("a NEW animation", edit_design.request(reading, brief))
        answer = json.loads(json.dumps(DESIGN))
        answer["animations"] = [{"at": "0:12", "words": "He kept his patience every single day.", "kind": "days",
                                 "piece": "", "why": "Patience day after day.",
                                 "make": "A row of seven day tiles that light up one by one, 'every single day'."},
                                {"at": "0:04", "words": "He was ill for eighteen years.", "kind": "time",
                                 "piece": "moment.media_card", "why": "The years.", "make": "ignored"}]
        design = edit_design.read(answer)
        self.assertEqual([item["make"][:5] for item in design.animations], ["A row", ""])
        self.assertIn("a new animation (A row of seven", edit_design.plan_text(design))
        provider = Claude()
        made = {"engine_name": "vidu-made/DayTiles", "props": {"title": "every single day", "y": 0.62}}
        with mock.patch("animation_maker.default_folder", return_value=Path("vidu-made")), \
                mock.patch("animation_maker.make", return_value=made) as making:
            self.assertTrue(agent_runtime.makes_animations(provider, talk().project, "polish"))
            agent_runtime._make_animations(design, provider, talk().project)
        making.assert_called_once()
        self.assertEqual(making.call_args.args[:2], (answer["animations"][0]["make"],
                                                     "He kept his patience every single day."))
        self.assertEqual((making.call_args.kwargs["width"], making.call_args.kwargs["height"]), (1080, 1920))
        # The project's own rate (30 or "30000/1001"): the second natural edit failed whole on "30.0" (17 Nov).
        self.assertEqual(making.call_args.kwargs["fps"], talk().project.fps)
        self.assertNotIsInstance(making.call_args.kwargs["fps"], float)
        self.assertEqual(design.animations[0]["made"], "vidu-made/DayTiles")
        broken = edit_design.read(answer)
        with mock.patch("animation_maker.default_folder", return_value=Path("vidu-made")), \
                mock.patch("animation_maker.make", side_effect=ValueError("Frame rate must be an integer")):
            agent_runtime._make_animations(broken, provider, talk().project)  # The edit goes on without it.
        self.assertNotIn("made", broken.animations[0])
        self.assertFalse(agent_runtime.makes_animations(mock.Mock(id="ollama"), talk().project, "polish"))
        project = auto_plan.plan_base(talk().project, "polish")
        edit_design.apply(reading, design)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        planned = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                            instruction=reading, design=design)
        renders = [step for step in planned.steps if step.cmd == "engine.render_layer"
                   and step.args["composition"] == "vidu-made/DayTiles"]
        self.assertEqual(len(renders), 1, [step.cmd for step in planned.steps])
        self.assertEqual(renders[0].args["props"], made["props"])
        self.assertNotIn("behind_speaker", renders[0].args, "no person mask: in front")
        # With the speaker's person mask (the runtime made it), a piece around his head sits behind it (b1v03's
        # value ring); a card under the captions stays in front of his chest, as in the approved edit.
        design.behind = {"key": "k" * 24, "in_ms": 0, "duration_ms": 20000, "rate": "30", "width": 64, "height": 36}
        planned = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                            instruction=reading, design=design)
        renders = [step for step in planned.steps if step.cmd == "engine.render_layer"]
        self.assertTrue(renders and not any("behind_speaker" in step.args for step in renders), "y 0.62: in front")
        # The captions shown with that card sit above it (the approved edit: "with / clients" over the client rows).
        captions = next(step for step in planned.steps if step.cmd == "captions.insert_template")
        box = captions.args["payload"]["graphic"]
        start = renders[0].args["start_ms"]
        during = [cue for cue in captions.args["cues"] if cue[0] < start + 2500 and cue[1] > start]
        self.assertTrue(during)
        for cue in during:
            self.assertLessEqual((cue[4]["y"] if len(cue) > 4 else box["y"]) + box["height"], 0.56 * 1920, cue)
        design.animations[0]["props"] = {"title": "every single day", "y": 0.2}
        planned = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                            instruction=reading, design=design)
        renders = [step for step in planned.steps if step.cmd == "engine.render_layer"]
        self.assertTrue(renders and all(step.args["behind_speaker"] is True and step.args["record"] == design.behind
                                        for step in renders), [step.args for step in renders])
        low = edit_compile.remap(12000, planned.removed, 0)
        self.assertTrue(low <= renders[0].args["start_ms"] < low + 3500, renders[0].args)

    def test_long_pauses_between_words_are_cut_like_the_b1v03_jump_cuts(self):
        # The owner's approved IMG_7188 edit like b1v03 cut the pauses inside its long sentences (54 s -> 43 s); the
        # natural edits cut none, because only pauses BETWEEN sentences were looked at (17 Nov 2026).
        import edit_compile
        editor = Editor(Project.new("Pauses"))
        editor.set_sequence_settings(width=1080, height=1920, fps=30)
        said = [(0, 400, "How"), (400, 700, "can"), (1700, 2100, "a"), (2100, 2600, "video"), (2600, 3000, "editor"),
                (3100, 3500, "make"), (4600, 5000, "money?"), (5000, 5400, "Start"), (5400, 6000, "today.")]
        cues = [[0, 5000, "How can a video editor make money?"], [5000, 6000, "Start today."]]
        source = Source(uuid.uuid4().hex, "talk.mp4", "talk.mp4", "Video", 6000, True, True, 1080, 1920, 30.0,
                        transcript=cues, transcript_words=[list(item) for item in said])
        editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=6000)
        reading = parse_instruction("make this video exactly like the b1v03 sample")
        brief = edit_brief.build_brief(editor.project, reading)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        gaps = edit_compile._talk_gaps(editor.project, brief, playbook)
        self.assertEqual(gaps, [(850, 1550), (3650, 4450)], "the 1 s pauses inside the sentence, 150 ms kept beside")
        plain = dict(playbook, timing={**playbook["timing"], "word_pause_max_ms": 0})
        self.assertEqual(edit_compile._talk_gaps(editor.project, brief, plain), [], "only between sentences")
        # The opening question is the hook: its pauses go too (b1v03 jump-cuts its hook); weak stretches stay.
        choices = edit_compile.default_choices(brief, playbook)
        choices.hook = brief.moments[0].id
        self.assertEqual(brief.moments[0].start_ms, 0)
        steps, removed, _cold, _groups = edit_compile._structure(editor.project, brief, playbook, choices, None, None,
                                                                  [])
        self.assertEqual(removed, [(850, 1550), (3650, 4450)], [step.args for step in steps])

    def test_the_hook_title_goes_big_behind_his_head_with_the_plan_s_person_mask(self):
        # The second natural edit (17 Nov 2026): "How Video Editors Make Money" as plain dark text in three lines
        # over his turban. With the person mask the plan made, a short title goes behind the head (decision 67).
        import auto_plan
        import edit_compile
        project = auto_plan.plan_base(talk().project, "polish")
        reading = parse_instruction(WORDS)
        brief = edit_brief.build_brief(project, reading)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        self.assertIn("1 to 3 short words, at most 4", edit_design.request(reading, brief))
        record = {"key": "t" * 24, "in_ms": 0, "duration_ms": 20000, "rate": "30", "width": 64, "height": 36}
        for title, behind in (("Eighteen years of patience", True), ("How Video Editors Make Money", False)):
            design = edit_design.read({**DESIGN, "title": title})
            design.behind = dict(record)
            edit_design.apply(reading, design)
            choices = edit_compile.default_choices(brief, playbook)
            choices.title = {"en": title}
            planned = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading,
                                                design=design)
            words = [step for step in planned.steps if step.cmd == "title.behind_speaker"]
            if behind:
                self.assertEqual([(step.args["text"], step.args["record"]) for step in words], [(title, record)])
                import rules_engine  # Long enough to read (the third natural edit 2: refused at 1.6 s).
                self.assertGreaterEqual(words[0].args["duration_ms"], 1500 + rules_engine.reading_ms(title, 17.0))
            else:
                self.assertEqual(words, [], "five words would be cut: the title stays a title")

    def test_claude_designs_with_the_frames_it_was_allowed_to_see(self):
        # The working-guide audit (18 Nov 2026): the design chose the colours "looking at the frames" but was sent
        # none; the frames went only to the later questions.
        class Seeing:
            id, model, supports_images, last_usage = "claude_cli", "opus", True, None

            def __init__(self):
                self.images = None

            def complete_json(self, system, prompt, schema, **options):
                self.images = options.get("images")
                return dict(DESIGN)
        reading = parse_instruction(WORDS)
        brief = edit_brief.build_brief(talk().project, reading)
        model = Seeing()
        self.assertIsNotNone(edit_design.ask(model, reading, brief, images=["a.jpg", "b.jpg"]))
        self.assertEqual(model.images, ["a.jpg", "b.jpg"])
        self.assertIn("The attached pictures are frames of this video", edit_design.request(reading, brief,
                                                                                         pictures=2))
        edit_design.ask(model, reading, brief)
        self.assertFalse(model.images, "none allowed: none sent")

    def test_a_video_with_no_talk_keeps_a_title_that_says_what_is_seen(self):
        # Proof run 4, IMG_0012 (a classroom, nobody speaks): the choices wrote a title about what is seen, the
        # design's empty title erased it, and nothing told the viewer what the video is.
        import rules_engine
        editor = Editor(Project.new("Class"))
        editor.set_sequence_settings(width=1920, height=1080, fps=30)
        source = Source(uuid.uuid4().hex, "class.mp4", "class.mp4", "Video", 20000, True, True, 1920, 1080, 30.0)
        editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=20000)

        class Silent(Claude):
            def complete_json(self, system, prompt, schema, **options):
                self.asked.append(prompt)
                if "explain" in schema.get("properties", {}):
                    return {**DESIGN, "title": "", "animations": [], "captions": False}
                if "title" in schema.get("properties", {}):
                    return {"title": {"en": "Our Classroom", "ur": "ہماری کلاس"}}
                return {}
        folder = Path(tempfile.mkdtemp(prefix="cutroom-design-"))
        rules = rules_engine.RuleStore(folder / "vidu").effective(goal="polish", aspect="landscape")
        ctx = Context(rules=rules, placeholders={}, known=None, playbook="auto",
                      instruction=parse_instruction("make a nice edit"))
        claude = Silent()
        with mock.patch.object(edit_design, "opening_title", wraps=edit_design.opening_title) as titled:
            agent_runtime.run(claude, editor.project, "polish", ctx)
        design_prompt = next(prompt for prompt in claude.asked if "THE OWNER'S WORDS" in prompt)
        self.assertIn("THIS VIDEO HAS NO TALK", design_prompt, "the editor is told what a silent video needs")
        self.assertIn("title: REQUIRED here", design_prompt)
        self.assertFalse(titled.call_args.args[2], "the run knows the video has no talk")
        untitled = edit_design.read({**DESIGN, "title": ""})
        chosen = {"en": "Our Classroom", "ur": "ہماری کلاس"}
        self.assertEqual(edit_design.opening_title(untitled, chosen, False), chosen, "what is seen keeps its title")
        self.assertEqual(edit_design.opening_title(untitled, chosen, True), {},
                         "a talk with no designed title still opens on his words alone")
        self.assertEqual(edit_design.opening_title(edit_design.read(DESIGN), chosen, False),
                         {"en": "Eighteen years of patience"}, "the design's own title wins")
        self.assertNotIn("THIS VIDEO HAS NO TALK", edit_design.request(parse_instruction(WORDS), edit_brief
                         .build_brief(talk().project, parse_instruction(WORDS))))

    def test_the_editor_s_grade_wins_over_the_mood_s(self):
        # Proof run 6, IMG_7188: the design wanted the warm room kept, skin natural, a little contrast - and the mood
        # "serious" gave "a moody, serious look (deeper shadows, less colour)". The editor names the grade now.
        import auto_plan
        import edit_compile
        project = auto_plan.plan_base(talk().project, "polish")
        notes = {}
        for grade in ("warm", ""):
            reading = parse_instruction(WORDS)  # "coloring": he asked for a grade
            design = edit_design.read({**DESIGN, "mood": "serious", "grade": grade})
            edit_design.apply(reading, design)
            brief = edit_brief.build_brief(project, reading)
            playbook = edit_compile.load_playbook("talking_head_motion_short")
            made = edit_compile.compile_plan(project, brief, playbook, edit_compile.default_choices(brief, playbook),
                                             instruction=reading, design=design)
            notes[grade] = next((note for note in made.notes if note.startswith("A colour grade")), "")
        self.assertIn("a warm, golden look", notes["warm"])
        self.assertIn("the editor chose it for this footage", notes["warm"])
        self.assertIn("a moody, serious look", notes[""], "no grade named: the mood picks, as before")
        self.assertIn("grade", edit_design.schema()["properties"])
        self.assertIn("- grade: the colour grade a colourist would give THIS footage", edit_design.request(
            parse_instruction(WORDS), edit_brief.build_brief(talk().project, parse_instruction(WORDS))))

    def test_a_design_with_no_title_opens_on_his_words_alone(self):
        # Edit 1 of IMG_7188 (17 Nov 2026): the design chose no headline (b1v03 has none), but the style made one
        # from a piece of the hook sentence: "LIFE AWAY WATCHING TUTORIALS".
        import auto_plan
        import edit_compile
        project = auto_plan.plan_base(talk().project, "polish")
        reading = parse_instruction(WORDS)
        brief = edit_brief.build_brief(project, reading)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        design = edit_design.read({**DESIGN, "title": ""})
        edit_design.apply(reading, design)
        choices = edit_compile.default_choices(brief, playbook)
        choices.title = {}
        planned = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading, design=design)
        self.assertFalse([slot for slot in planned.slots if slot.move == "title"], "no title of its own")
        plain = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading)
        self.assertTrue([slot for slot in plain.slots if slot.move == "title"], "without a design: as before")

    def test_the_speaker_s_person_mask_is_made_once_for_pieces_behind_the_head(self):
        import subject_isolation
        project = talk().project
        speaker = project.clips[0]
        record = {"key": "m" * 24, "in_ms": 0, "duration_ms": 20000}
        import engines
        with mock.patch.dict(engines.WINDOW, {"data_dir": Path("data")}), \
                mock.patch.object(subject_isolation, "available", return_value=True), \
                mock.patch.object(subject_isolation, "model_for", return_value=Path("model.tflite")) as model, \
                mock.patch.object(subject_isolation, "mask_record", return_value=record) as made, \
                mock.patch.object(subject_isolation, "segment_clip") as segment:
            self.assertEqual(agent_runtime.speaker_mask(project), record)
        model.assert_called_once_with(Path("data"), 1080, 1920)
        path = project.source(speaker.source_id).path
        self.assertEqual(made.call_args.args[0], path)
        self.assertEqual((made.call_args.kwargs["in_ms"], made.call_args.kwargs["duration_ms"]), (0, 20000))
        self.assertEqual(segment.call_args.args[:2], (path, record))
        self.assertEqual(speaker.subject_mask, {}, "the project is not changed")
        with mock.patch.dict(engines.WINDOW, {"data_dir": Path("data")}), \
                mock.patch.object(subject_isolation, "available", return_value=True), \
                mock.patch.object(subject_isolation, "model_for", return_value=None):
            self.assertIsNone(agent_runtime.speaker_mask(project), "no person model: none")

    def test_the_design_names_tools_and_a_failed_step_is_corrected_once(self):
        """The owner (17 Nov 2026): Vidu should use every tool with the help of the CLI. A strong model reads every
        tool card and the timeline's ids; its tool steps are checked on a copy, and the ones that fail go back to it
        once with the reason."""
        import command_catalog
        import rules_engine
        command_catalog.install_commands()
        tools = edit_design.allowed_tools()
        self.assertIn("audio.cut_fades", tools)
        self.assertNotIn("timeline.extract_many", tools, "the brain's structure owns the cuts")
        from auto_plan import NOT_FOR_MODELS
        self.assertFalse(NOT_FOR_MODELS & set(tools), "never one of the owner's own tools")
        self.assertIn("- audio.cut_fades", edit_design.tools_text())
        self.assertEqual([item["cmd"] for item in edit_design.read_tools(
            [{"cmd": "audio.cut_fades", "args_json": '{"fade_ms": 12}', "why": "a"},
             {"cmd": "timeline.extract_many", "args_json": "{}", "why": "b"},
             {"cmd": "audio.cut_fades", "args_json": "not json", "why": "c"}])], ["audio.cut_fades"])

        class ToolClaude(Claude):
            def complete_json(self, system, prompt, schema, **options):
                self.asked.append(prompt)
                properties = schema.get("properties", {})
                if "explain" in properties:
                    self.timeline_seen = "THE TIMELINE" in prompt and "ALL TOOLS YOU MAY NAME" in prompt
                    return dict(DESIGN, tools=[
                        {"cmd": "graphic.insert_motion_overlay", "why": "light at the turn",
                         "args_json": '{"preset": "light_sweep", "start_ms": 9000, "duration_ms": 1100}'},
                        {"cmd": "graphic.insert_motion_overlay", "why": "a sweep at the end",
                         "args_json": '{"preset": "no_such_preset", "start_ms": 15000, "duration_ms": 1100}'}])
                if set(properties) == {"tools"}:
                    self.repair_prompt = prompt
                    return {"tools": [{"cmd": "graphic.insert_motion_overlay", "why": "a sweep at the end",
                                       "args_json": '{"preset": "light_sweep", "start_ms": 15000, '
                                                    '"duration_ms": 1100}'}]}
                return {}
        folder = Path(tempfile.mkdtemp(prefix="cutroom-design-tools-"))
        rules = rules_engine.RuleStore(folder / "vidu").effective(goal="polish", aspect="vertical")
        ctx = Context(rules=rules, placeholders={}, known=None, playbook="auto", instruction=parse_instruction(WORDS))
        claude = ToolClaude()
        plan, _trace = agent_runtime.run(claude, talk().project, "polish", ctx)
        self.assertTrue(claude.timeline_seen, "every tool card and the timeline's ids")
        self.assertIn("no_such_preset", claude.repair_prompt, "the failed step went back with its reason")
        reasons = {step.reason: step for step in plan.steps}
        self.assertIn("The plan: light at the turn", reasons)
        self.assertEqual(reasons["The plan: light at the turn"].args["start_ms"], 9000)
        corrected = [step for step in plan.steps if step.reason.startswith("The plan (corrected)")]
        self.assertEqual([(step.cmd, step.args["preset"], step.args["start_ms"]) for step in corrected],
                         [("graphic.insert_motion_overlay", "light_sweep", 15000)])
        self.assertFalse(any("no_such_preset" in json.dumps(step.args) for step in plan.steps))

    def test_a_fact_piece_only_where_the_line_says_that_fact(self):
        """The owner's IMG_7188 review (17 Nov 2026): a "BUT" over "without wasting his life watching tutorials" -
        a piece that shows a fact showed its defaults on a line that did not say it."""
        import edit_compile
        placed = []

        def add(move, start, end, **values):
            placed.append((move, values.get("asset")))
            return True
        for piece, said, wanted in (("moment.inverted_word", "without wasting his life watching tutorials", False),
                                    ("moment.inverted_word", "But if you simply dedicate", True),
                                    ("moment.day_grid", "The real secret is a personal brand.", False),
                                    ("moment.day_grid", "next 30 days to posting consistently", True),
                                    ("moment.value_ring", "I have coached 1000 Fiverr editors", True),
                                    ("moment.media_card", "watching tutorials", True),
                                    # The approved b1v03 edit of IMG_7188 (16 Nov): client messages on this line.
                                    ("moment.notice_stack", "This is where businesses and clients trust", True),
                                    ("moment.link_rows", "The real secret is a personal brand.", False)):
            placed.clear()
            done = edit_compile._design_one("key_phrase", said, 0, 2400, "test", {}, [], add, "medium", True, False,
                                            piece=piece)
            self.assertEqual(done, wanted, (piece, said))
            if wanted:
                self.assertTrue(placed[0][1].startswith(piece + "#"), placed)

    def test_only_pieces_that_stand_alone_are_offered(self):
        # The underline (select_line) draws under words on screen and has no words of its own: offered as a piece
        # it was never placed (the first natural edit of IMG_7188, 17 Nov 2026).
        import edit_design
        self.assertNotIn("moment.select_line", edit_design.pieces())
        self.assertIn("moment.notice_stack", edit_design.pieces())

    def test_the_animations_take_the_design_s_colour_set_else_the_b1v03_look(self):
        """The owner's IMG_7188 review (17 Nov 2026): "the animations' colour matching is awful" - the talking-head
        style drew every piece in Clean Cards (dark blue, a teal stage, red). It now uses Glass Blue (the b1v03
        look he liked), and the design picks the colour set that sits on the footage."""
        import auto_plan
        import edit_compile
        project = auto_plan.plan_base(talk().project, "polish")
        reading = parse_instruction(WORDS)
        brief = edit_brief.build_brief(project, reading)
        playbook = edit_compile.load_playbook("talking_head_motion_short")
        self.assertEqual(playbook["look"]["motion_look"], "glass_blue")
        choices = edit_compile.default_choices(brief, playbook)
        for chosen, expected in (("mono_gold", "mono_gold"), ("", "glass_blue")):
            design = edit_design.read({**DESIGN, "motion_look": chosen})
            made = edit_compile.compile_plan(project, brief, playbook, choices, instruction=reading, design=design)
            looks = {step.args.get("look") for step in made.steps if step.cmd == "graphic.insert_motion_overlay"}
            self.assertEqual(looks, {expected}, chosen)
        self.assertEqual(edit_design.read({**DESIGN, "motion_look": "neon"}).motion_look, "")

    def test_every_ai_designs_and_only_a_strong_one_names_tools(self):
        class Small:
            id = "ollama"
        # Every real AI designs (the owner: Vidu always takes help from the AI); only a strong one names tools.
        self.assertTrue(agent_runtime.designs(Claude()))
        self.assertTrue(agent_runtime.designs(Small()))
        self.assertFalse(agent_runtime.designs(None))
        self.assertTrue(agent_runtime.strong(Claude()))
        self.assertFalse(agent_runtime.strong(Small()))


if __name__ == "__main__":
    unittest.main()
