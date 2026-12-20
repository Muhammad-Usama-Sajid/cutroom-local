"""Polish on a video with little or no talk: the motion-graphics recipe (polish_recipe.py; the owner's request 100 of
14 November 2026 - words that fit the video, "something moving every 2 seconds").

The planner used to write a generic "Title" and a slow zoom on his silent family clip: it never saw the pictures and
had to invent the animation command by command. Now:
1. the model sees a few frames when it can see and the video's mode allows it (Local: never off this PC; a paid
   provider after the frames notice), and writes only the words - in the video's title languages - and the layouts;
2. Cutroom builds every layout itself from its own commands (one motion title each), in the safe area, off the
   faces, timed to fill the video with something new every 2 s; Urdu right to left in Gulzar, Latin in white bold;
3. no Quran text and no religious claim beyond the simple greetings and duas; such words are asked again once.
No network: the models are stand-ins.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
import uuid

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import agent_runtime
import ai_providers
import auto_edit_window
import auto_plan
import polish_recipe
import rules_engine
import vision
from agent_runtime import Context, Limits
from composition_data import checked_project
from media_engine import discover_tools, probe_media
from polish_recipe import Item, Recipe
from project import Editor, Project, Source

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
URDU, LATIN = polish_recipe.URDU_FONT, polish_recipe.LATIN_FONT


def picture_project(width=1080, height=1920, duration=21000, words=(), path="family.mp4"):
    editor = Editor(Project.new("Family"))
    editor.set_sequence_settings(width=width, height=height, fps=30)
    source = Source(uuid.uuid4().hex, str(path), Path(path).name, "Video", duration, True, False, width, height, 30.0,
                    transcript_words=[list(item) for item in words])
    editor.add_clip(editor.add_source(source), "v1", start_ms=0, in_ms=0, duration_ms=duration)
    return editor


def answer(*items, particles=True, zoom=True, summary="Warm titles for a family breakfast.", seen="A family eats."):
    return {"seen": seen, "items": [dict(layout=layout, **texts) for layout, texts in items], "particles": particles,
            "zoom": zoom, "summary": summary}


FIVE = (("title_band", {"ur": "خوشیوں بھرا ناشتہ", "en": "A happy breakfast"}),
        ("kinetic_words", {"ur": "ہم سب ایک ساتھ", "en": "All of us together"}),
        ("lower_third", {"ur": "گھر کا ناشتہ", "en": "Breakfast at home"}),
        ("kinetic_words", {"ur": "ماشاءاللہ کیا خوبصورت لمحہ", "en": "MashaAllah, a lovely moment"}),
        ("closing_line", {"ur": "خاندان ہی خوشی ہے", "en": "Family is joy"}))


class Model:
    """A planning model stand-in: answers in turn; ``sees``: supports_images; records requests and pictures."""
    id, model = "scripted", "test"

    def __init__(self, *answers, sees=False):
        self.answers, self.sees = list(answers), sees
        self.prompts, self.systems, self.images, self.schemas, self.last_usage = [], [], [], [], None

    @property
    def supports_images(self):
        return self.sees

    def complete_json(self, system, prompt, schema, *, name="plan", timeout=600, images=None):
        self.systems.append(system)
        self.prompts.append(prompt)
        self.schemas.append(schema)
        self.images.append(images)
        return self.answers.pop(0) if self.answers else answer()


def children(project):
    """{clip id: the inner project} of the project's motion titles."""
    found = {}
    for clip in project.clips:
        graphic = project.source(clip.source_id).graphic
        if graphic is not None and graphic.kind == "composition":
            found[clip.id] = checked_project(graphic.composition)
    return found


def applied(editor, recipe, faces=None):
    steps = polish_recipe.build_steps(editor.project, recipe, faces=faces)
    auto_plan.dry_run(editor.project, steps, {})
    errors = [(step.cmd, step.error) for step in steps if step.error]
    if errors:
        raise AssertionError(errors)
    auto_plan.apply_plan(editor, auto_plan.Plan("polish", "", steps), list(range(len(steps))))
    return steps


class WordsTests(unittest.TestCase):
    def test_quran_text_and_religious_claims_are_refused(self):
        check = polish_recipe.check_text
        self.assertIn("Quran", check("بِسْمِ اللَّهِ الرَّحْمَٰنِ الرَّحِيمِ", "ar"))
        for text, language in (("Family is a blessing from Allah", "en"), ("اللہ کی نعمت", "ur"),
                               ("سورہ یاسین کی تلاوت", "ur"), ("The Prophet's way", "en"),
                               ("A verse for the family", "en"), ("جنت جیسا گھر", "ur")):
            self.assertIn("religious claim", check(text, language), text)
        for text, language in (("MashaAllah, a lovely moment", "en"), ("ماشاءاللہ کیا خوبصورت لمحہ", "ur"),
                               ("ما شاء الله", "ar"), ("الحمد للہ", "ur"), ("May Allah bless our home", "en"),
                               ("A trip to Islamabad", "en"), ("Eid Mubarak", "en"), ("اللہ برکت دے", "ur"),
                               ("ہم سب ایک ساتھ", "ur"), ("A happy breakfast", "en")):
            self.assertEqual(check(text, language), "", text)
        self.assertIn("Urdu script", check("A happy breakfast", "ur"))
        self.assertIn("Latin letters", check("ناشتہ", "en"))
        self.assertIn("only the greetings", check("صباح الخير", "ar"))
        self.assertIn("empty", check("  ", "en"))

    def test_the_answer_is_ordered_checked_and_cut_to_the_video(self):
        raw = answer(("kinetic_words", {"ur": "ہم سب ایک ساتھ", "en": "All of us together"}),
                     ("title_band", {"ur": "خوشیوں بھرا ناشتہ", "en": "A happy breakfast"}),
                     ("closing_line", {"ur": "خاندان ہی خوشی ہے", "en": "Family is joy"}),
                     ("title_band", {"ur": "دوسرا عنوان", "en": "Second title"}),
                     ("lower_third", {"ur": "اللہ کی نعمت", "en": "A gift"}),
                     ("lower_third", {"ur": "گھر", "en": "Blessing from Allah"}),
                     ("swirl", {"ur": "گھر", "en": "Home"}))
        recipe, problems = polish_recipe.read_answer(raw, ["ur", "en"], 8)
        self.assertEqual([(item.layout, item.texts.get("ur")) for item in recipe.items],
                         [("title_band", "خوشیوں بھرا ناشتہ"), ("kinetic_words", "ہم سب ایک ساتھ"),
                          ("kinetic_words", "دوسرا عنوان"), ("lower_third", "گھر"),
                          ("closing_line", "خاندان ہی خوشی ہے")])
        self.assertEqual(recipe.items[3].texts, {"ur": "گھر"}, "Its English claim is left out, the Urdu label stays")
        self.assertEqual(len(problems), 3)
        self.assertTrue(any("'swirl' is not one of the layouts" in problem for problem in problems))
        self.assertTrue((recipe.particles, recipe.zoom))
        short, _problems = polish_recipe.read_answer(raw, ["ur", "en"], 2)
        self.assertEqual([item.layout for item in short.items], ["title_band", "closing_line"])
        self.assertEqual(polish_recipe.read_answer({"summary": "Nothing.", "steps": []}, ["ur"], 4)[0].items, [])

    def test_the_schema_asks_for_every_title_language(self):
        schema = polish_recipe.answer_schema(["en", "ur"])
        item = schema["properties"]["items"]["items"]
        self.assertEqual(item["required"], ["layout", "en", "ur"])
        self.assertEqual(item["properties"]["layout"]["enum"], list(polish_recipe.LAYOUTS))
        self.assertEqual(list(schema["properties"])[:2], ["seen", "items"], "What it sees, before the words")
        self.assertEqual(polish_recipe.languages_of([]), ["ur", "en"])
        self.assertEqual(polish_recipe.languages_of(["en", "fr", "ar", "ur"]), ["en", "ar"])


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_each_layout_is_one_motion_title_built_from_cutroom_commands(self):
        editor = picture_project()
        recipe = Recipe([Item(layout, texts) for layout, texts in FIVE], particles=True, zoom=True)
        steps = applied(editor, recipe)
        self.assertEqual([step.cmd for step in steps], ["effect.apply_preset"] + ["title.insert_motion"] * 6)
        self.assertIn("\"خوشیوں بھرا ناشتہ\" / \"A happy breakfast\"", steps[2].reason)
        inner = children(editor.project)
        self.assertEqual(len(inner), 6)
        kinds, fonts_used = set(), set()
        for child in inner.values():
            for clip in child.clips:
                for effect in clip.effects:
                    kinds.add(effect.kind)
                    if effect.kind == "transform" and len(effect.keyframes.get("scale", [])) > 10:
                        kinds.add("spring")
                graphic = child.source(clip.source_id).graphic
                if graphic.kind == "text":
                    fonts_used.add((graphic.font_family, graphic.bold, graphic.stroke_width > 0, graphic.color))
        self.assertTrue({"transform", "draw_on", "spring"} <= kinds, kinds)
        self.assertIn((LATIN, True, False, polish_recipe.WHITE), fonts_used, "White bold Latin")
        self.assertTrue(any(family == URDU and stroke for family, _bold, stroke, _color in fonts_used),
                        "Urdu in Gulzar, thickened by a stroke of its own colour")
        zoom = editor.project.clips[0].effects[0]
        self.assertEqual(zoom.kind, "transform", "The slow zoom is a Transform animated from 1.0 to ZOOM_TO")
        self.assertEqual([(key.time_ms, key.value) for key in zoom.keyframes["scale"]],
                         [(0, 1.0), (21000, polish_recipe.ZOOM_TO)])

    def test_the_layouts_take_a_motion_look(self):
        import motion_look
        editor = picture_project()
        steps = polish_recipe.build_steps(editor.project, Recipe([Item(layout, texts) for layout, texts in FIVE],
                                                                 particles=True), look="clean_cards")
        auto_plan.dry_run(editor.project, steps, {})
        self.assertEqual([(step.cmd, step.error) for step in steps if step.error], [])
        auto_plan.apply_plan(editor, auto_plan.Plan("polish", "", steps), list(range(len(steps))))
        colours, families = set(), set()
        for child in children(editor.project).values():
            for source in child.sources:
                graphic = source.graphic
                colours.update(c.lower() for c in (graphic.color, graphic.gradient_color) if c)
                if graphic.kind == "text":
                    families.add((graphic.font_family, graphic.stroke_width > 0))
        palette = motion_look.CLEAN_CARDS.palette
        gold = {colour.lower() for colour in (polish_recipe.GOLD, polish_recipe.GOLD_DEEP, polish_recipe.GOLD_LINE,
                                              polish_recipe.DARK, polish_recipe.SPARKLE)}
        self.assertEqual(colours & gold, set(), "No gold and no dark brown band in the look")
        self.assertTrue({palette["navy"], palette["accent"], palette["cream"], palette["paper"]} <= colours, colours)
        self.assertIn((motion_look.family("clean_cards", "headline"), False), families, "Latin in the headline font")
        self.assertIn((URDU, True), families, "Urdu still in Gulzar, thickened")
        self.assertIs(polish_recipe._PALETTE.get(), polish_recipe.PALETTE, "The look is only for that build")

    def test_something_moves_every_two_seconds_and_the_layouts_fill_the_video(self):
        for duration, count in ((21233, 5), (9000, 2), (30000, 7)):
            editor = picture_project(duration=duration)
            items = [Item(layout, texts) for layout, texts in (FIVE * 2)[:count]]
            applied(editor, Recipe(items))
            slots = sorted((clip.start_ms, clip.end_ms) for clip in editor.project.clips
                           if clip.id in children(editor.project))
            self.assertEqual(slots[0][0], 0)
            self.assertEqual(slots[-1][1], duration)
            self.assertTrue(all(first[1] == second[0] for first, second in zip(slots, slots[1:])), slots)
            times = polish_recipe.motion_times(editor.project)
            gaps = [later - earlier for earlier, later in zip([0, *times], [*times, duration])]
            self.assertLessEqual(max(gaps), polish_recipe.BEAT_MS, (duration, gaps))

    def test_the_schedule(self):
        self.assertEqual(len(polish_recipe.schedule(21233, 5)), 5)
        self.assertEqual(polish_recipe.schedule(4000, 5), [(0, 4000)], "A short video holds one layout")
        self.assertEqual(polish_recipe.schedule(1000, 3), [])
        long = polish_recipe.schedule(120000, 8)
        self.assertEqual((long[0][0], long[-1][1]), (0, 120000))
        self.assertTrue(all(end - start <= polish_recipe.MAX_SLOT_MS for start, end in long))
        self.assertEqual(polish_recipe.item_count(21233), 5)
        self.assertEqual(polish_recipe.item_count(600000), polish_recipe.MAX_ITEMS)

    def boxes(self, editor):
        """[(clip id, box, time)] of every motion title, every 250 ms between its entrance (a lower third slides in
        from outside the frame, a spring overshoots) and its exit."""
        found = []
        inner = children(editor.project)
        for clip in editor.project.clips:
            if clip.id not in inner:
                continue
            for at in range(clip.start_ms + 1200, clip.end_ms - 700, 250):
                found += [(clip_id, box, at) for clip_id, box, _role in vision.graphic_boxes(editor.project, at)
                          if clip_id == clip.id]
        return found

    def test_inside_the_safe_area_and_off_the_faces(self):
        for width, height in ((1080, 1920), (1920, 1080)):
            editor = picture_project(width, height)
            applied(editor, Recipe([Item(layout, texts) for layout, texts in FIVE]))
            found = self.boxes(editor)
            self.assertTrue(found)
            zones = rules_engine.button_zones(editor.project, [])
            for clip_id, (x, y, w, h), at in found:
                self.assertGreaterEqual(x, 0.05 * width - 1, (clip_id, at))
                self.assertLessEqual(x + w, 0.95 * width + 1, (clip_id, at))
                self.assertGreaterEqual(y, 0.05 * height - 1, (clip_id, at))
                self.assertLessEqual(y + h, 0.95 * height + 1, (clip_id, at))
                for zx, zy, zw, zh in zones:  # A Short's button areas.
                    self.assertFalse(x < zx + zw and zx < x + w and y < zy + zh and zy < y + h, (clip_id, at))
        # A face in the top part while the title shows: the title goes where no head is.
        editor = picture_project()
        face = (400.0, 250.0, 260.0, 300.0)
        faces = {at: [face] for at in range(500, 4200, 1000)}
        applied(editor, Recipe([Item(layout, texts) for layout, texts in FIVE]), faces=faces)
        head = rules_engine.head_box(face)
        title = [box for _clip_id, box, at in self.boxes(editor) if at < 4000]
        self.assertTrue(title)
        for box in title:
            self.assertEqual(polish_recipe._overlap(box, head), 0.0, box)
        plain = picture_project()
        applied(plain, Recipe([Item(layout, texts) for layout, texts in FIVE]))
        first = [box for _clip_id, box, at in self.boxes(plain) if at < 4000]
        self.assertLess(max(y + h / 2 for _x, y, _w, h in first), 0.3 * 1920, "Without faces: at the top")

    def test_urdu_words_run_right_to_left(self):
        editor = picture_project()
        applied(editor, Recipe([Item("kinetic_words", {"ur": "ہم سب ایک ساتھ", "en": "All of us together"}),
                                Item("lower_third", {"ur": "گھر کا ناشتہ"})]))
        inner = list(children(editor.project).values())
        kinetic = inner[0]
        words = {kinetic.source(clip.source_id).name: kinetic.source(clip.source_id).graphic for clip in kinetic.clips}
        self.assertEqual([words[f"Word {n}"].text for n in range(1, 5)], ["ہم", "سب", "ایک", "ساتھ"])
        xs = [words[f"Word {n}"].x for n in range(1, 5)]
        self.assertEqual(xs, sorted(xs, reverse=True), "The first word stands at the right")
        self.assertEqual(words["Word 1"].font_family, URDU)
        starts = [clip.start_ms for clip in inner[0].clips if inner[0].source(clip.source_id).name.startswith("Word")]
        self.assertEqual(starts, sorted(starts), "They come in one by one, the first first")
        label = next(clip for clip in inner[1].clips if inner[1].source(clip.source_id).name == "Label box")
        box = inner[1].source(label.source_id).graphic
        self.assertGreater(box.x + box.width / 2, 1080 / 2, "An Urdu label stands at the right (its reading side)")

    def test_the_zoom_leaves_an_animated_transform_alone(self):
        editor = picture_project()
        clip_id = editor.project.clips[0].id
        transform = editor.add_effect(clip_id, "transform")
        editor.set_keyframe(clip_id, transform, "x", 0, 40.0)
        steps = polish_recipe.build_steps(editor.project, Recipe([], zoom=True))
        self.assertEqual(steps, [])


class RuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-polish-recipe-"))
        cls.video = cls.folder / "family.mp4"
        ffmpeg, _probe = discover_tools()
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=180x320:r=30:d=8", "-c:v", "libx264", "-preset", "ultrafast", str(cls.video)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="data-", dir=self.folder))
        editor = Editor(Project.new("Family"))
        editor.set_sequence_settings(width=180, height=320, fps=30)
        source = editor.add_source(probe_media(self.video))
        editor.add_clip(source, "v1", start_ms=0, in_ms=0, duration_ms=8000)
        self.project = editor.project
        self.store = vision.VisionStore(self.data)

    def context(self, **values):
        return Context(rules=rules_engine.RuleStore(self.data / "vidu").effective(goal="polish", aspect="vertical"),
                       placeholders={}, known=None, vision_store=self.store, recipe=True, **values)

    def test_frames_go_only_when_allowed_and_the_model_sees(self):
        seeing = Model(answer(*FIVE[:2]), sees=True)
        plan, trace = agent_runtime.run(seeing, self.project, "polish", self.context(frames_allowed=True,
                                                                                     languages=["ur", "en"]))
        pictures = seeing.images[0]
        self.assertEqual(len(pictures), polish_recipe.FRAMES)
        self.assertTrue(all(Path(path).is_file() and Path(path).suffix == ".jpg" for path in pictures))
        self.assertIn(f"The {polish_recipe.FRAMES} pictures are frames of this video", seeing.prompts[0])
        self.assertIn("say in one short sentence what the pictures show", seeing.prompts[0])
        self.assertIn("The model saw 4 frames of the video.", plan.notes)
        self.assertEqual(seeing.systems[0], polish_recipe.SYSTEM)
        self.assertEqual([step.cmd for step in plan.steps if not step.error],
                         ["effect.apply_preset", "title.insert_motion", "title.insert_motion",
                          "title.insert_motion"])
        self.assertIn("plan", [item.kind for item in trace.steps])
        for allowed, sees, why in ((False, True, "pictures do not go to this model for this video"),
                                   (True, False, "this model reads text only")):
            model = Model(answer(*FIVE[:1]), sees=sees)
            plan, _trace = agent_runtime.run(model, self.project, "polish", self.context(frames_allowed=allowed))
            self.assertIsNone(model.images[0], "No picture is sent")
            self.assertIn(f"You cannot see the pictures ({why})", model.prompts[0])
            self.assertIn(f"The model did not see the pictures: {why}.", plan.notes)

    def test_the_request_names_the_title_languages_and_the_rules(self):
        model = Model(answer(("title_band", {"en": "A happy day", "ar": "ما شاء الله"})))
        plan, _trace = agent_runtime.run(model, self.project, "polish", self.context(languages=["en", "ar"]))
        prompt = model.prompts[0]
        goal_line = next(line for line in prompt.splitlines() if line.startswith("Goal: "))
        self.assertIn("This video has no talk and no transcript", goal_line)
        self.assertIn("Write every item in English (\"en\") and Arabic (\"ar\", in Arabic script)", prompt)
        self.assertIn("Never write Quran text, a verse, a hadith or a religious claim", prompt)
        self.assertNotIn("recitation", prompt.lower())
        self.assertEqual(model.schemas[0]["properties"]["items"]["items"]["required"], ["layout", "en", "ar"])
        self.assertIn("\"A happy day\" / \"ما شاء الله\"", plan.steps[-1].reason)

    def test_words_cutroom_cannot_use_are_asked_again_once(self):
        bad = answer(("title_band", {"ur": "اللہ کی نعمت", "en": "A blessing from Allah"}),
                     ("closing_line", {"ur": "خاندان ہی خوشی ہے", "en": "Family is joy"}))
        good = answer(("title_band", {"ur": "خوشیوں بھرا دن", "en": "A happy day"}),
                      ("closing_line", {"ur": "خاندان ہی خوشی ہے", "en": "Family is joy"}))
        model = Model(bad, good)
        plan, trace = agent_runtime.run(model, self.project, "polish", self.context())
        self.assertEqual(len(model.prompts), 2)
        self.assertIn("Cutroom could not use these words:", model.prompts[1])
        self.assertIn("religious claim", model.prompts[1])
        reasons = " ".join(step.reason for step in plan.steps)
        self.assertIn("A happy day", reasons)
        self.assertNotIn("Allah", reasons)
        self.assertIn("fix", [item.kind for item in trace.steps])
        stubborn = Model(bad, bad, bad)
        plan, _trace = agent_runtime.run(stubborn, self.project, "polish", self.context())
        self.assertEqual(len(stubborn.prompts), 2, "Asked again once, no more")
        self.assertNotIn("Allah", " ".join(step.reason for step in plan.steps))
        self.assertTrue(any(note.startswith("Words Cutroom could not use were left out") for note in plan.notes))

    def test_an_empty_answer_changes_nothing(self):
        plan, _trace = agent_runtime.run(Model({"summary": "Nothing to do.", "steps": []}), self.project, "polish",
                                         self.context())
        self.assertEqual((plan.summary, plan.steps), ("Nothing to do.", []))

    def test_the_team_and_the_plan_without_vidu_use_the_recipe(self):
        model = Model(answer(*FIVE[:1], particles=False, zoom=False))
        plan, trace = agent_runtime.run_team(model, self.project, "polish", self.context(), limits=Limits())
        self.assertEqual(len(model.prompts), 1, "One request for the words: no Director, no members")
        self.assertEqual(model.systems[0], polish_recipe.SYSTEM)
        self.assertEqual([step.cmd for step in plan.steps if not step.error], ["title.insert_motion"])
        model = Model(answer(*FIVE[:1], particles=False, zoom=False))
        plan = auto_plan.make_plan(model, self.project, "polish", recipe=True, vision_store=self.store,
                                   frames_allowed=True)
        self.assertEqual([step.cmd for step in plan.steps if not step.error], ["title.insert_motion"])
        old = Model({"summary": "s", "steps": []})
        agent_runtime.run(old, self.project, "polish", Context(placeholders={}))
        self.assertEqual(old.systems[0], auto_plan.SYSTEM, "Without the recipe Polish plans as before")

    def test_ollama_says_whether_the_model_sees(self):
        provider = ai_providers.make("ollama", endpoint="http://127.0.0.1:11434", model="llama3:8b")
        key = ai_providers._ollama_key(provider.endpoint, provider.model)
        with mock.patch.dict(ai_providers._OLLAMA_FACTS, {key: {"vision": True}}), \
                mock.patch.object(ai_providers, "_request", side_effect=AssertionError("no network")):
            self.assertTrue(polish_recipe.can_see(provider), "Ollama's own answer, not the name")
        seeing_name = ai_providers.make("ollama", endpoint="http://127.0.0.1:11434", model="qwen3.5:4b")
        key = ai_providers._ollama_key(seeing_name.endpoint, seeing_name.model)
        with mock.patch.dict(ai_providers._OLLAMA_FACTS, {key: {"vision": False}}):
            self.assertFalse(polish_recipe.can_see(seeing_name))
        self.assertFalse(polish_recipe.can_see(mock.Mock(id="scripted")))


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-polish-window-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.window = mock.Mock(data_dir=self.folder)
        with mock.patch.object(auto_edit_window.AutoEditController, "__init__", lambda self, window: None):
            self.controller = auto_edit_window.AutoEditController(self.window)
        self.controller.window = self.window

    def test_frames_go_by_the_videos_mode_and_the_notice(self):
        controller = self.controller
        here, paid = ai_providers.PROVIDERS["ollama"], ai_providers.PROVIDERS["claude"]
        with mock.patch.object(controller, "_consent", return_value=True) as consent, \
                mock.patch.object(controller, "video_mode", return_value=("local", 1.0)):
            self.assertTrue(controller.frames_allowed(None, here), "A model on this PC: no question")
            self.assertFalse(controller.frames_allowed(None, paid), "Local: pictures never leave this PC")
            consent.assert_not_called()
        for mode in ("paid", "mixed"):
            for agreed in (True, False):
                with mock.patch.object(controller, "_consent", return_value=agreed) as consent, \
                        mock.patch.object(controller, "video_mode", return_value=(mode, 1.0)):
                    self.assertEqual(controller.frames_allowed(None, paid), agreed)
                    consent.assert_called_once_with("claude", "frames")
        self.assertFalse(controller.frames_allowed(mock.Mock(id="unknown"), None))

    def test_the_recipe_is_for_polish_on_a_video_with_little_or_no_talk(self):
        controller = self.controller
        self.window.editor.project = picture_project().project
        self.assertTrue(controller.uses_recipe("polish"))
        self.assertFalse(controller.uses_recipe("clean_talk"))
        words = [(start, start + 400, "word") for start in range(0, 20000, 500)]
        self.window.editor.project = picture_project(words=words).project
        self.assertFalse(controller.uses_recipe("polish"), "A talk: Polish plans as before")
        self.window.editor.project = picture_project(words=words[:4]).project
        self.assertTrue(controller.uses_recipe("polish"), "Little talk")
        with mock.patch.object(controller, "video_languages", return_value={"title": ["en", "ur"]}):
            self.assertEqual(controller.title_languages(), ["en", "ur"])
        with mock.patch.object(controller, "video_languages", side_effect=AttributeError):
            self.assertEqual(controller.title_languages(), [])

    def test_the_planning_work_hands_the_recipe_to_the_runtime(self):
        controller = self.controller
        controller.tools = mock.Mock()
        self.window.editor.project = picture_project().project
        ctx = Context()
        vidu = mock.Mock()
        vidu.context.return_value = ctx
        with mock.patch.object(controller, "_vidu", create=True, return_value=vidu), \
                mock.patch.object(controller, "style_text", return_value=""), \
                mock.patch.object(controller, "islamic_text", return_value=""), \
                mock.patch.object(controller, "feedback_text", return_value=""), \
                mock.patch.object(controller, "team_on", return_value=False), \
                mock.patch.object(controller, "video_languages", return_value={"title": ["ur", "en"]}), \
                mock.patch.object(auto_edit_window, "transcript_budget", return_value=4000):
            controller._planning_work("polish", mock.Mock(id="ollama"), ai_providers.PROVIDERS["ollama"], {})
        self.assertEqual((ctx.recipe, ctx.frames_allowed, ctx.languages), (True, True, ["ur", "en"]))


if __name__ == "__main__":
    unittest.main()
