"""The story maker (story_maker.py, decision 84): Claude writes the video's animation in ONE style of the owner's
Style Library, Cutroom checks it, Claude looks at its stills, Cutroom renders it. A fake provider and a fake renderer;
the style card and its prompt are written here (never the owner's library files)."""

from __future__ import annotations

from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import engines
import story_maker
import style_library

PROMPT = ("I want an animated video in the \"Test Canvas\" style.\n\nMY CONTENT\n[No topic yet. Ask me first.]\n\n"
          "VOICEOVER TIMING\n[No timing pasted yet.]\n\nHow to use the timing:\n- Build TL from the times.\n\n"
          "REFERENCE SOURCE (the complete working file)\n```html\n<!doctype html><html></html>\n```\n")
CARD = {"id": "test-canvas", "name": "Test Canvas", "family": "Explainer", "width": 720, "height": 1280,
        "footage": False}
FOOTAGE_CARD = {"id": "punch-captions", "name": "Punch Captions", "family": "Edit Overlay", "width": 720,
                "height": 1280, "footage": True}
WORDS = [(0.0, 0.4, "آج"), (0.4, 0.9, "تین"), (0.9, 1.5, "باتیں"), (2.0, 2.6, "پہلی"), (2.6, 3.2, "بات"),
         (6.0, 6.6, "صبر"), (8.0, 9.0, "end")]


def page(marker: str = "first") -> str:
    return ("<!DOCTYPE html><html><head><title>t</title></head><body><canvas></canvas><script>"
            f"/* {marker} */ const DURATION = 10; window.DURATION = DURATION; window.seek = (t) => t;"
            + " " * story_maker.MIN_HTML + "</script></body></html>")


class FakeProvider:
    id = "fake"
    model = "fake-model"

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []

    def complete_text(self, system, prompt, *, images=(), timeout=0, progress=None, cancel_event=None):
        self.requests.append({"system": system, "prompt": prompt, "images": list(images)})
        self.last_usage = {"input": 100, "output": 50}
        return self.answers.pop(0)


class FakeRenderer:
    def __init__(self, folder: Path, *, problems=None):
        self.folder = folder
        self.problems = list(problems or [])  # One list of problems per check_page call ([] = fine)
        self.checked, self.rendered, self.still_times = [], [], []

    def check_page(self, html, *, footage=None, width=0, height=0):
        self.checked.append(html)
        return self.problems.pop(0) if self.problems else []

    def stills(self, html, times, *, footage=None, width=0, height=0, out_dir=None):
        self.still_times.append(list(times))
        made = []
        for index, _time in enumerate(times):
            path = self.folder / f"still-{index}.png"
            path.write_bytes(b"png")
            made.append(str(path))
        return made

    def contact_sheet(self, pngs, labels, target=None):
        path = self.folder / "sheet.jpg"
        path.write_bytes(b"jpg")
        return str(path)

    def render(self, html, *, footage=None, duration=0.0, width=0, height=0, fps=30, out_dir="", progress=None,
               cancel=None, spans=None):
        self.rendered.append({"html": html, "footage": footage, "duration": duration, "size": (width, height),
                              "spans": spans})
        progress(0.5, "progress 50%")
        clips = [(start, end, str(self.folder / f"part-{index}.mp4"), False) for index, (start, end)
                 in enumerate(spans)]
        return SimpleNamespace(clips=clips, score=str(self.folder / "score.wav"), log="")


class StoryMakerTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="cutroom-story-test-"))
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.renderer = FakeRenderer(self.folder)
        self.data = self.folder / "data"  # The story assets (the Urdu font) go here, never into the owner's data.
        patcher = mock.patch.dict(style_library._DATA, {"dir": self.data})
        patcher.start()
        self.addCleanup(patcher.stop)

    def make(self, answers, *, card=CARD, beats=None, **options):
        provider = FakeProvider(answers)
        beats = beats if beats is not None else [story_maker.Beat(0.4, 3.2, "تین باتیں", "three points")]
        story = story_maker.make_story(card, WORDS, duration=10.0, provider=provider, out_dir=self.folder / "out",
                                       prompt=PROMPT, renderer=self.renderer, beats=beats, footage="foot.mp4",
                                       **options)
        return story, provider

    def test_the_request_is_his_prompt_filled_with_a_short_cutroom_note(self):
        story, provider = self.make([page(), "OK"], language="ur", islamic=True, brief="calm, a few graphics",
                                    faces=[(1.0, (300, 200, 400, 500))], protected=[(5.0, 7.0)])
        request = provider.requests[0]["prompt"]
        self.assertIn("I want an animated video in the \"Test Canvas\" style.", request)  # His own prompt
        self.assertIn("REFERENCE SOURCE (the complete working file)", request)
        self.assertNotIn("[No topic yet", request)  # The placeholders are filled
        self.assertNotIn("[No timing pasted", request)
        self.assertIn("0.40 0.90 تین", request)  # The edited words with their new times
        self.assertIn("calm, a few graphics", request)
        self.assertIn("0.40-3.20 s: \"تین باتیں\" - show: three points", request)
        note = request.split("CUTROOM NOTE")[1]
        self.assertIn("Noto Nastaliq Urdu", note)
        self.assertIn("right to left", note)
        self.assertIn("1080x1920", note)
        self.assertIn("exactly 10.00 s", note)
        self.assertIn("My face is here", note)
        self.assertIn("x 28%-65%, y 10%-36%", note)
        self.assertIn("5.00-7.00 s is Quran recitation", note)
        self.assertIn("no music bed", note)
        self.assertIn("whole HTML file only", note)
        self.assertLess(len(note), 2000)  # A short note: his prompt does the rest
        self.assertEqual(story.style_name, "Test Canvas")
        self.assertTrue((self.folder / "out" / "request.txt").is_file())

    def test_the_story_is_built_around_the_editor_s_idea_not_a_guess_from_the_kind(self):
        # Proof run 7 (4 Dec 2026, IMG_0012, a classroom): the request said only "a family moment video", so the
        # page was about "Picking The Best Frame"; the design's title "Reading Time" and what it saw never reached it.
        _story, provider = self.make([page(), "OK"], kind="family_moment",
                                     idea='Its title: "Reading Time". A slow pan around a classroom of children.')
        request = provider.requests[0]["prompt"]
        self.assertIn('Its title: "Reading Time". A slow pan around a classroom of children.', request)
        self.assertIn("build the story around THIS", request)
        silent = story_maker.content_text(CARD, [], duration=10.0, kind="family_moment")
        self.assertIn("Nobody speaks in it.", silent)
        self.assertNotIn("Every word below is really said", silent)

    def test_a_beat_starts_on_its_own_scene(self):
        # Proof run 8 (4 Dec 2026, IMG_7188): a beat began during the page's change from an earlier scene, and a
        # big, cut-off "THE REAL SECRET" flashed for 0.15 s as it mixed in.
        _story, provider = self.make([page(), "OK"])
        note = provider.requests[0]["prompt"].split("CUTROOM NOTE")[1]
        self.assertIn("at each beat's start its own scene is already fully on screen", note)
        _story, provider = self.make([page(), "OK"], card=FOOTAGE_CARD, beats=[])
        note = provider.requests[0]["prompt"].split("CUTROOM NOTE")[1]
        self.assertNotIn("each beat's start", note, "a style over the whole footage has no beats to cut out")

    def test_an_english_video_gets_no_urdu_or_islamic_lines(self):
        _story, provider = self.make([page(), "OK"], language="en")
        note = provider.requests[0]["prompt"].split("CUTROOM NOTE")[1]
        self.assertNotIn("Nastaliq", note)
        self.assertNotIn("Islamic", note)

    def test_a_bad_page_goes_back_once_with_the_exact_problems(self):
        self.renderer.problems = [["window.seek threw: TypeError x is undefined"], []]
        story, provider = self.make([page("bad"), page("good"), "OK"])
        self.assertEqual(len(provider.requests), 3)
        fix = provider.requests[1]["prompt"]
        self.assertIn("window.seek threw: TypeError x is undefined", fix)
        self.assertIn(PROMPT.splitlines()[0], fix)  # The same request with the problems
        self.assertEqual(story.rounds, 1)
        self.assertIn("good", Path(story.page).read_text(encoding="utf-8"))

    def test_an_answer_without_a_page_goes_back_once(self):
        story, provider = self.make(["Sorry, here is my plan.", page(), "OK"])
        self.assertIn("no whole HTML page", provider.requests[1]["prompt"])
        self.assertEqual(story.rounds, 1)

    def test_a_page_still_bad_after_one_fix_is_refused(self):
        self.renderer.problems = [["nothing drawn"], ["nothing drawn"]]
        with self.assertRaises(story_maker.StoryError) as caught:
            self.make([page(), page()])
        self.assertIn("nothing drawn", str(caught.exception))
        self.assertEqual(self.renderer.rendered, [])

    def test_a_missing_font_is_fetched_by_cutroom_and_never_sent_to_claude(self):
        # 28 Nov 2026, Storybook: three fonts not in the local cache went to Claude as "problems"; Claude cannot
        # fetch a font, so a whole rewrite (15 min) was wasted and the run failed.
        import story_render
        missing = story_render.MISSING_FONT.format(family="Playfair Display")
        self.assertEqual(story_render.missing_font(missing), "Playfair Display")
        self.assertEqual(story_render.missing_font("nothing drawn"), "")
        self.renderer.problems = [[missing], []]
        asked = []
        html = page().replace("<title>", "<link href=\"https://fonts.googleapis.com/css2?family=Playfair+Display:"
                                         "ital,wght@1,700&display=swap\" rel=\"stylesheet\"><title>")

        def fetch(*, fonts, three):
            asked.append((fonts, three))
            return {"problems": []}
        with mock.patch.object(style_library, "fetch_assets", side_effect=fetch):
            story, provider = self.make([html, "OK"])
        self.assertEqual(asked, [({"Playfair Display": {(1, 700)}}, False)], "Only the page's missing font")
        self.assertEqual(len(provider.requests), 2, "The page and the look round: no fix round for a font")
        self.assertEqual(story.rounds, 0)
        self.assertEqual(len(self.renderer.rendered), 1)

    def test_a_font_that_cannot_be_fetched_stops_in_plain_words_with_no_claude_round(self):
        import story_render
        self.renderer.problems = [[story_render.MISSING_FONT.format(family="Anton")]]
        with mock.patch.object(style_library, "fetch_assets",
                               return_value={"problems": ["The font Anton could not be downloaded (offline)."]}):
            with self.assertRaises(story_maker.StoryError) as caught:
                self.make([page()])
        self.assertIn("could not be downloaded", str(caught.exception))
        self.assertIn("nothing was sent to Claude", str(caught.exception))
        self.assertEqual(self.renderer.rendered, [])

    def test_a_cut_off_page_is_asked_for_again_whole_and_shorter_not_as_faults(self):
        # 28 Nov 2026: the 91 kB Storybook page came back as its last 3 kB only (too long for one answer).
        tail = page()[page().index("<script>"):]
        self.assertTrue(story_maker.cut_off(tail))
        self.assertTrue(story_maker.cut_off(page()[:200]))
        self.assertFalse(story_maker.cut_off(page()))
        self.assertFalse(story_maker.cut_off("Sorry, here is my plan."))
        story, provider = self.make([tail, page("whole"), "OK"])
        again = provider.requests[1]["prompt"]
        self.assertIn("cut off", again)
        self.assertIn("shorter", again)
        self.assertNotIn("Your page has these problems", again)
        self.assertEqual(story.rounds, 1)
        self.assertIn("whole", Path(story.page).read_text(encoding="utf-8"))
        with self.assertRaises(story_maker.StoryError) as caught:
            self.make([tail, tail])
        self.assertIn("cut off twice", str(caught.exception))

    def test_math_random_and_the_network_are_problems(self):
        self.assertTrue(any("Math.random" in item for item in story_maker.page_problems(
            page().replace("(t) => t", "(t) => Math.random()"), duration=10)))
        self.assertTrue(any("network" in item for item in story_maker.page_problems(
            page().replace("/* first */", "fetch('x');"), duration=10)))
        self.assertTrue(any("loads" in item for item in story_maker.page_problems(
            page().replace("<title>", "<script src=\"https://evil.example/x.js\"></script><title>"), duration=10)))
        self.assertEqual(story_maker.page_problems(
            page().replace("<title>", "<link href=\"https://fonts.googleapis.com/css2?family=Anton\"><title>"),
            duration=10), [])

    def test_claude_looks_at_the_stills_and_its_fixed_page_is_used(self):
        story, provider = self.make([page("first"), page("fixed after the stills")])
        look = provider.requests[1]
        self.assertEqual(look["images"], [str(self.folder / "sheet.jpg")])
        self.assertIn("contact sheet", look["prompt"])
        self.assertEqual(self.renderer.still_times[0], [0.65, 1.8, 2.9])  # Start, middle, end of the beat
        self.assertEqual(story.rounds, 1)
        self.assertIn("fixed after the stills", self.renderer.rendered[0]["html"])

    def test_ok_after_the_stills_renders_the_checked_page(self):
        story, provider = self.make([page("first"), "OK"])
        self.assertEqual(len(provider.requests), 2)
        self.assertEqual(story.rounds, 0)
        self.assertIn("first", self.renderer.rendered[0]["html"])

    def test_a_fix_after_the_stills_that_fails_the_checks_keeps_the_checked_page(self):
        self.renderer.problems = [[], ["page error"]]
        story, _provider = self.make([page("first"), page("broken fix")])
        self.assertIn("first", self.renderer.rendered[0]["html"])
        self.assertTrue(any("kept" in note for note in story.notes))

    def test_beats_in_the_recitation_are_never_rendered(self):
        beats = [story_maker.Beat(0.4, 3.2, "تین باتیں"), story_maker.Beat(5.5, 6.8, "صبر")]
        story, _provider = self.make([page(), "OK"], beats=beats, protected=[(5.0, 7.0)])
        self.assertEqual([(clip["start_ms"], clip["end_ms"]) for clip in story.clips], [(400, 3200)])
        self.assertIn("window.SPANS = [[0.4, 3.2]]", self.renderer.rendered[0]["html"])

    def test_a_beat_split_by_the_recitation_keeps_its_two_sides(self):
        self.assertEqual(story_maker.spans_for(CARD, [story_maker.Beat(1.0, 9.0)], 10.0, [(4.0, 6.0)]),
                         [(1.0, 4.0), (6.0, 9.0)])

    def test_only_recitation_left_is_a_plain_error(self):
        with self.assertRaises(story_maker.StoryError):
            self.make([page(), "OK"], beats=[story_maker.Beat(5.5, 6.8, "صبر")], protected=[(5.0, 7.0)])

    def test_the_result_has_the_clips_the_score_and_the_beats(self):
        story, _provider = self.make([page(), "OK"])
        self.assertEqual(story.clips, [{"start_ms": 400, "end_ms": 3200, "path": str(self.folder / "part-0.mp4"),
                                        "has_alpha": False, "words": "تین باتیں"}])
        self.assertEqual(story.score, str(self.folder / "score.wav"))
        self.assertEqual(story.score_ms, 10000)
        self.assertEqual(story.tokens, {"input": 200, "output": 100})
        self.assertEqual(self.renderer.rendered[0]["size"], (1080, 1920))
        self.assertEqual(self.renderer.rendered[0]["footage"], "foot.mp4")
        args = story.args(islamic=True)
        self.assertEqual((args["style"], args["score_ms"], args["islamic"]), ("Test Canvas", 10000, True))
        used = story.used()
        self.assertEqual(used["beats"], [{"start": 0.4, "end": 3.2, "words": "تین باتیں", "what": "three points"}])

    def test_a_footage_style_covers_the_whole_video_and_turns_cutroom_captions_off(self):
        story, provider = self.make([page(), "OK"], card=FOOTAGE_CARD, protected=[(5.0, 7.0)])
        self.assertIn("for the WHOLE video", provider.requests[0]["prompt"])
        self.assertEqual([(clip["start_ms"], clip["end_ms"]) for clip in story.clips], [(0, 5000), (7000, 10000)])
        self.assertTrue(story.full)
        self.assertTrue(story.captions_off)

    def test_the_prompt_is_read_from_his_library_at_run_time(self):
        library = SimpleNamespace(prompt_text=mock.Mock(return_value=PROMPT))
        with mock.patch.object(story_maker, "_library", return_value=library):
            story_maker.make_story(CARD, WORDS, duration=10.0, provider=FakeProvider([page(), "OK"]),
                                   out_dir=self.folder / "o", renderer=self.renderer,
                                   beats=[story_maker.Beat(0.4, 3.2, "x")])
        library.prompt_text.assert_called_once_with(CARD, "voiceover")

    def test_an_urdu_page_names_cutroom_nastaliq_the_renderer_serves_it_and_the_spans(self):
        """The Urdu font is served like the style's other fonts (style_library's font css), not inlined: the
        inline copy made every page about 0.9 MB larger."""
        _story, provider = self.make([page(), "OK"], language="ur")
        rendered = self.renderer.rendered[0]
        self.assertIn(story_maker.URDU_LINK, rendered["html"])
        self.assertIn("family=Noto+Nastaliq+Urdu", rendered["html"])
        self.assertNotIn("data:font", rendered["html"])
        self.assertNotIn("base64", rendered["html"])
        self.assertLess(len(rendered["html"]), 4000)
        self.assertEqual(rendered["spans"], [(0.4, 3.2)])
        self.assertIn(story_maker.URDU_LINK, self.renderer.checked[0])
        self.assertNotIn("base64", provider.requests[1]["prompt"])  # Claude sees its own page, not the font
        css = style_library.font_css(self.data / "story_assets")
        self.assertIn("Noto Nastaliq Urdu", css)
        self.assertIn("font-family: 'Noto Nastaliq Urdu'; font-style: normal; font-weight: 400 700; font-display: "
                      "block; src: url(http://cutroom.story/assets/fonts/notonastaliqurdu-cutroom.ttf) "
                      "format('truetype')", css["Noto Nastaliq Urdu"])
        served = self.data / "story_assets" / "fonts" / "notonastaliqurdu-cutroom.ttf"
        self.assertEqual(served.read_bytes(), story_maker.URDU_FONT.read_bytes())  # Cutroom's own copy (OFL)
        self.assertTrue((self.data / "story_assets" / "licences" / "notonastaliqurdu-OFL.txt").is_file())
        rows = style_library.rewrite_list(rendered["html"], self.data / "story_assets")
        self.assertEqual(rows, [(story_maker.URDU_LINK.split('href="')[1].split('"')[0],
                                 "local fonts: Noto Nastaliq Urdu")])
        _story, _provider = self.make([page(), "OK"], language="en")
        self.assertNotIn("@font-face", self.renderer.rendered[1]["html"])
        self.assertNotIn("Nastaliq", self.renderer.rendered[1]["html"])

    def test_without_a_data_folder_the_urdu_font_is_still_in_the_page(self):
        with mock.patch.dict(style_library._DATA, {"dir": None}), \
                mock.patch.dict("os.environ", {"CUTROOM_DATA_DIR": ""}), \
                mock.patch.dict(engines.WINDOW, {"data_dir": None}):
            html = story_maker.with_urdu_font(page())
        self.assertIn("@font-face{font-family:'Noto Nastaliq Urdu';src:url(data:font/ttf;base64,", html)
        self.assertNotIn(story_maker.URDU_LINK, html)

    def test_html_comes_out_of_a_code_fence(self):
        self.assertEqual(story_maker.extract_html(f"Here it is:\n```html\n{page()}\n```\nAssumed: none."), page())
        self.assertEqual(story_maker.extract_html("no page"), "")

    def test_a_missing_heading_goes_first(self):
        self.assertTrue(story_maker.fill_prompt("BODY", "c", "t").startswith("MY CONTENT\nc"))

    def test_claude_code_is_asked_for_plain_text_with_its_frames(self):
        """Through the provider's public complete_text (no private _ask call from here): plain text, the frames,
        and every token - the cached ones too."""
        import claude_cli
        calls = {}

        def ask(_self, exe, system, request, deadline, progress, cancel_event, frames=(), *, model="", env=None):
            calls.update(request=request, frames=frames, model=model, env=env)
            progress("working", 0, 0, 4000)
            return page(), {"input": 7, "output": 3, "cache_read": 2, "cache_write": 1}
        sheet = self.folder / "sheet.jpg"
        sheet.write_bytes(b"jpg")
        provider = claude_cli.ClaudeCliProvider(endpoint="claude.exe", model="opus")
        heard = []
        with mock.patch.object(claude_cli, "sign_in_problem"), \
                mock.patch.object(claude_cli.ClaudeCliProvider, "executable", return_value="claude.exe"), \
                mock.patch.object(claude_cli.ClaudeCliProvider, "_ask", ask):
            answer, usage = story_maker.ask_text(provider, "system", "make it", images=[sheet], progress=heard.append)
        self.assertEqual(answer, page())
        self.assertEqual(usage, {"input": 7, "output": 3, "cache_read": 2, "cache_write": 1})
        self.assertEqual(provider.last_usage, {"input": 7, "output": 3})
        self.assertNotIn("JSON", calls["request"])
        self.assertEqual([name for _source, name in calls["frames"]], ["frame_01.jpg"])
        self.assertEqual(calls["model"], "opus")
        self.assertEqual(calls["env"], {"CLAUDE_CODE_MAX_OUTPUT_TOKENS": "64000"}, "A whole page may be long")
        self.assertEqual(heard, ["Claude is writing (4 s)..."])

    def test_story_maker_never_calls_the_providers_private_ask(self):
        source = Path(story_maker.__file__).read_text(encoding="utf-8")
        self.assertNotIn("._ask(", source)


STORYBOARD_PROMPT = PROMPT.replace("I want an animated video", "STORYBOARD FIRST PROMPT: I want an animated video")
CLONE_PROMPT = ("I want you to learn how to make code-drawn animated videos, then recreate a NEW style from the "
                "screenshot(s) I've attached.\n\nMY TOPIC: [No topic yet. Ask me for my topic before building.]\n\n"
                "STEP 2: STUDY MY SCREENSHOT AND WRITE A STYLE CARD\n\n=== LIBRARY PROMPT (reference only) ===\n\n"
                + PROMPT)
PLAN = ("Beat 1: 0.40-3.20 | تین باتیں | three cards stack up\n2. 0:05.5-0:06.8 | صبر | one word glows\n"
        "Assumed: nothing.")


class StoryboardAndCloneTest(unittest.TestCase):
    """Wave 2: his storyboard-first prompt (the storyboard is shown, the build goes on without waiting) and his
    clone prompt with the screenshots attached."""

    setUp = StoryMakerTest.setUp

    def library(self, prompt: str):
        library = SimpleNamespace(prompt_text=mock.Mock(return_value=prompt))
        patcher = mock.patch.object(story_maker, "_library", return_value=library)
        patcher.start()
        self.addCleanup(patcher.stop)
        return library

    def make_planned(self, answers, **options):
        provider = FakeProvider(answers)
        story = story_maker.make_story(CARD, WORDS, duration=10.0, provider=provider, out_dir=self.folder / "out",
                                       renderer=self.renderer, footage="foot.mp4", **options)
        return story, provider

    def test_the_storyboard_prompt_is_used_its_beats_are_reported_and_the_build_does_not_wait(self):
        library = self.library(STORYBOARD_PROMPT)
        heard = []
        story, provider = self.make_planned([PLAN, page("built"), "OK"], storyboard=True, on_storyboard=heard.append)
        library.prompt_text.assert_called_once_with(CARD, "voiceover-storyboard")
        first = provider.requests[0]["prompt"]
        self.assertTrue(first.startswith("STORYBOARD FIRST PROMPT"))  # His own storyboard-first prompt
        self.assertIn("0.40 0.90 تین", first)
        note = first.split("CUTROOM NOTE")[1]
        self.assertIn("STORYBOARD NOW", note)
        self.assertIn("do not wait for my OK", note)
        self.assertNotIn("whole HTML file only", note)
        lines = ["0.4-3.2 s: \"تین باتیں\" - three cards stack up", "5.5-6.8 s: \"صبر\" - one word glows"]
        self.assertEqual(heard, [lines])
        self.assertEqual(story.storyboard, lines)
        self.assertEqual(story.used()["storyboard"], lines)
        build = provider.requests[1]["prompt"]  # Straight on: no question back to the owner
        self.assertTrue(build.startswith(first))
        self.assertIn("YOUR STORYBOARD (your last answer, kept as it is):\n" + PLAN, build)
        self.assertIn("you do not need my OK", build)
        self.assertIn("whole HTML file only", build.split("YOUR STORYBOARD")[1])
        self.assertEqual(len(provider.requests), 3)
        self.assertEqual(self.renderer.rendered[0]["spans"], [(0.4, 3.2), (5.5, 6.8)])  # The storyboard's beats
        self.assertIn("built", self.renderer.rendered[0]["html"])
        self.assertTrue((self.folder / "out" / "storyboard.txt").is_file())

    def test_without_a_listener_the_storyboard_goes_to_the_progress_lines(self):
        self.library(STORYBOARD_PROMPT)
        said = []
        self.make_planned([PLAN, page(), "OK"], storyboard=True, progress=said.append)
        board = next(line for line in said if line.startswith("The storyboard"))
        self.assertIn("0.4-3.2 s: \"تین باتیں\"", board)

    def test_given_beats_stay_the_rendered_parts_and_the_storyboard_keeps_to_them(self):
        self.library(STORYBOARD_PROMPT)
        story, provider = self.make_planned([PLAN, page(), "OK"], storyboard=True,
                                            beats=[story_maker.Beat(1.0, 2.5, "x")])
        self.assertIn(story_maker.WHERE_GIVEN, provider.requests[0]["prompt"])
        self.assertEqual(self.renderer.rendered[0]["spans"], [(1.0, 2.5)])
        self.assertEqual(len(story.storyboard), 2)

    def test_a_storyboard_with_only_recitation_left_is_a_plain_error(self):
        self.library(STORYBOARD_PROMPT)
        with self.assertRaises(story_maker.StoryError):
            self.make_planned(["0.4-3.2 | تین | x", page(), "OK"], storyboard=True, protected=[(0.0, 4.0)])
        self.assertEqual(self.renderer.rendered, [])

    def test_the_storyboard_lines_are_read_in_seconds_or_minutes(self):
        beats = story_maker.storyboard_beats(
            "| 0:01.0-0:02.5 | ONE | a |\n**3 - 5 s | TWO | b**\n4-6 | OVERLAP | c\n9-12 | END |\n"
            "no times here\n7-7.2 | SHORT | d", 10.0)
        self.assertEqual([(beat.start, beat.end, beat.words, beat.what) for beat in beats],
                         [(1.0, 2.5, "ONE", "a"), (3.0, 5.0, "TWO", "b"), (9.0, 10.0, "END", "")])

    def test_a_clone_request_carries_his_clone_prompt_and_the_screenshots(self):
        library = self.library(CLONE_PROMPT)
        shots = []
        for index in range(5):
            shot = self.folder / f"shot-{index}.png"
            shot.write_bytes(b"png")
            shots.append(str(shot))
        plan = "STYLE CARD\nPalette: #101010 background.\nSTORYBOARD\n" + PLAN
        built = page("cloned").replace("</body>", "<!-- STYLE PROMPT\nUse this new look. -->\n</body>")
        story, provider = self.make_planned([plan, built, "OK"], images=shots)
        library.prompt_text.assert_called_once_with(CARD, "clone")
        first = provider.requests[0]
        self.assertEqual(first["images"], shots[:4])  # At most four pictures, attached as claude_cli takes frames
        self.assertEqual(provider.requests[1]["images"], shots[:4])  # The build sees them too
        self.assertIn("MY TOPIC: My own recorded talking-head video", first["prompt"])
        self.assertIn("VOICEOVER TIMING (my edited video's words", first["prompt"])
        self.assertIn("0.40 0.90 تین", first["prompt"])
        self.assertNotIn("[No topic yet. Ask me for my topic", first["prompt"])
        self.assertIn("MY CONTENT\n[No topic yet. Ask me first.]", first["prompt"])  # The reference part as it is
        note = first["prompt"].split("CUTROOM NOTE")[1]
        self.assertIn("My 4 screenshot(s) are attached", note)
        self.assertIn("without waiting", note)
        build = provider.requests[1]["prompt"]
        self.assertIn("YOUR STYLE CARD AND STORYBOARD", build)
        self.assertIn("<!-- STYLE PROMPT", build)
        self.assertEqual(story.style_id, "clone-test-canvas")
        self.assertEqual(story.style_name, "Cloned look (Test Canvas)")
        self.assertEqual(Path(story.style_prompt).read_text(encoding="utf-8"), "Use this new look.")
        self.assertEqual((self.folder / "out" / "style-card.txt").read_text(encoding="utf-8"),
                         "STYLE CARD\nPalette: #101010 background.")
        self.assertEqual(self.renderer.rendered[0]["spans"], [(0.4, 3.2), (5.5, 6.8)])
        self.assertEqual(story.args()["style"], "Cloned look (Test Canvas)")

    def test_the_clone_line_goes_first_when_the_prompt_has_no_topic_line(self):
        self.assertTrue(story_maker.fill_clone("BODY", "c", "t").startswith("MY TOPIC: c\n\nVOICEOVER TIMING"))
        self.assertEqual(story_maker.style_prompt("<html><!-- other --></html>"), "")


if __name__ == "__main__":
    unittest.main()
