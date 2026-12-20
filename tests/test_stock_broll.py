"""Claude is the boss, Cutroom fetches the stock (the owner, 20 Nov 2026; decisions 81, 82): the design names B-roll
moments with an English search, Cutroom finds free stock (Pexels / Pixabay video with keys, else Openverse /
Wikimedia photos; never a non-commercial licence), downloads it once, and places it at the final timing; Claude also
chooses the caption style from the library. No network here: a fake source serves a real small video."""
import os
from pathlib import Path
import subprocess
import tempfile
import types
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import agent_runtime  # noqa: E402
import edit_brief  # noqa: E402
import edit_compile  # noqa: E402
import edit_design  # noqa: E402
import stock_broll  # noqa: E402
from agent_runtime import Context  # noqa: E402
from edit_brief import parse_instruction  # noqa: E402
from media_engine import discover_tools  # noqa: E402
from tests.test_edit_brain import talk_project  # noqa: E402

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def result(source, ident, kind, use="commercial", width=1080, height=1920, title=None, url="", duration_ms=None):
    """A stock result in the shape of the hub's sources (extensions/asset-hub/sources.result)."""
    return {"source": source, "id": ident, "kind": kind, "title": ident if title is None else title,
            "creator": "A. Maker", "licence": "Pexels License" if source == "pexels" else "CC0",
            "credit": f"by A. Maker on {source}", "url": url, "width": width, "height": height,
            "duration_ms": (8000 if kind == "video" else 0) if duration_ms is None else duration_ms, "use": use,
            "download": f"https://example.com/{ident}", "ext": ".mp4" if kind == "video" else ".jpg"}


class FakeSource:
    def __init__(self, ident, needs_key, answers, clip):
        self.id, self.needs_key, self.answers, self.clip, self.asked = ident, needs_key, answers, clip, []

    def search(self, transport, query, kind, limit, key=""):
        self.asked.append((query, kind, bool(key)))
        return [item for item in self.answers.get(kind, []) if item]

    def download(self, transport, item, target, key=""):
        if item.get("kind") == "photo":  # A real picture: stock_broll checks a photo is a usable scene (1 Dec).
            picture(Path(target), "scene")
        else:
            Path(target).write_bytes(Path(self.clip).read_bytes())
        return Path(target)


class Policy:
    """content_policy.ContentPolicy stand-in: a file whose name holds "bad" is blocked."""

    def __init__(self):
        self.checked = []

    def check_file(self, path, media_type=None, duration_ms=None):
        self.checked.append(Path(path).name)
        return types.SimpleNamespace(usable="bad" not in Path(path).name)


class StockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-stock-"))
        cls.clip = cls.folder / "shot.mp4"
        ffmpeg, _probe = discover_tools()
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=270x480:r=30:d=8", "-c:v", "libx264", "-preset", "ultrafast", str(cls.clip)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)

    def hub(self, answers_by_source):
        sources = {ident: FakeSource(ident, ident in ("pexels", "pixabay"), answers, self.clip)
                   for ident, answers in answers_by_source.items()}
        return types.SimpleNamespace(BY_ID=sources, Transport=lambda agent: object()), sources

    def test_a_video_with_a_key_else_a_free_photo_never_a_non_commercial_one(self):
        moments = [{"at": "0:12", "words": "money", "query": "stack of coins"}]
        hub, sources = self.hub({"pexels": {"video": [result("pexels", "v1", "video",
                                                             url="https://www.pexels.com/video/stack-of-coins-1/")]},
                                 "pixabay": {},
                                 "openverse": {"photo": [result("openverse", "nc", "photo", use="noncommercial"),
                                                         result("openverse", "p1", "photo")]},
                                 "wikimedia": {}})
        data = Path(tempfile.mkdtemp(prefix="cutroom-stock-data-"))
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            made, notes = stock_broll.fetch(moments, data, vertical=True, keys={"pexels": "k"}, policy=Policy())
            self.assertEqual([(item["origin"], item["kind"], item["at_ms"]) for item in made],
                             [("pexels", "video", 12000)])
            self.assertTrue(Path(made[0]["path"]).is_file() and Path(made[0]["path"]).parent == data / "stock")
            self.assertEqual(made[0]["source"]["media_type"], "Video")
            self.assertIn("Pexels License", notes[-1])
            made, notes = stock_broll.fetch(moments, data, vertical=True, keys={}, policy=Policy())
        self.assertEqual([(item["origin"], item["asset_id"]) for item in made], [("openverse", "openverse:p1")],
                         "No key: a free photo, and never the non-commercial one")
        self.assertIn("No Pexels or Pixabay key", notes[0])
        self.assertFalse(any(kind == "video" for _q, kind, _key in sources["pexels"].asked[1:]),
                         "Without a key Pexels is not asked")

    def test_nothing_found_or_no_network_never_stops_the_edit(self):
        hub, _sources = self.hub({"pexels": {}, "pixabay": {}, "openverse": {}, "wikimedia": {}})
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            made, notes = stock_broll.fetch([{"at": "0:05", "query": "robot arm"}], self.folder, vertical=True,
                                            keys={}, policy=Policy())
        self.assertEqual(made, [])
        self.assertTrue(any("No B-roll found for \"robot arm\"" in note for note in notes), notes)
        self.assertEqual(stock_broll.clock_ms("1:05.5"), 65500)
        self.assertIsNone(stock_broll.clock_ms("soon"))

    def test_every_file_passes_the_content_check_first(self):
        hub, _sources = self.hub({"pexels": {}, "pixabay": {}, "wikimedia": {},
                                  "openverse": {"photo": [result("openverse", "bad", "photo")]}})
        policy = Policy()
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            made, notes = stock_broll.fetch([{"at": "0:05", "query": "beach"}], self.folder, vertical=True,
                                            keys={}, policy=policy)
        self.assertEqual(made, [])
        self.assertEqual(policy.checked, ["openverse-bad.jpg"])
        self.assertIn("left out by the content check", " ".join(notes))

        class Broken:
            def check_file(self, *args, **kwargs):
                raise RuntimeError("no model")
        hub, _sources = self.hub({"pexels": {}, "pixabay": {}, "wikimedia": {},
                                  "openverse": {"photo": [result("openverse", "p2", "photo")]}})
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            made, notes = stock_broll.fetch([{"at": "0:05", "query": "beach"}], self.folder, vertical=True,
                                            keys={}, policy=Broken())
        self.assertEqual(made, [], "Not checked means not used")
        self.assertIn("content check could not run", " ".join(notes))

    def test_the_compiled_plan_places_it_at_the_final_timing_never_on_a_verse(self):
        editor = talk_project()  # A recitation 20-28 s, a long pause before 40 s.
        record = __import__("dataclasses").asdict(__import__("media_engine").probe_media(self.clip))
        stock = [{"at_ms": at, "words": "", "query": query, "path": str(self.clip),
                  "source": dict(record, id=ident, path=str(self.folder / f"{query}.mp4")),
                  "kind": "video", "origin": "pexels", "asset_id": f"pexels:{ident}", "licence": "Pexels License",
                  "credit": "by A. Maker on Pexels"}
                 for at, query, ident in ((5000, "stack of coins", "a" * 32), (22000, "on the verse", "b" * 32),
                                          (46000, "city at night", "c" * 32))]
        for item in stock:
            Path(item["source"]["path"]).write_bytes(self.clip.read_bytes())
        brief = edit_brief.build_brief(editor.project, parse_instruction("cut the pauses, captions"))
        playbook = edit_compile.load_playbook(brief.style)
        made = edit_compile.compile_plan(editor.project, brief, playbook,
                                         edit_compile.default_choices(brief, playbook), stock=stock)
        apply = next(step for step in made.steps if step.cmd == "broll.apply")
        placed = {item["anchor"]: item["at_ms"] for item in apply.args["proposals"]}
        self.assertEqual(set(placed), {"stack of coins", "city at night"}, "Never on the recitation")
        self.assertEqual(placed["city at night"], edit_compile.remap(46000, made.removed, 0))
        ctx = Context(rules=[], placeholders={}, known=None)
        result_project, _judged = agent_runtime.validate_steps(
            editor.project, made.steps, ctx, agent_runtime._check_context(editor.project, ctx, "captions"))
        self.assertEqual([(step.cmd, step.error) for step in made.steps if step.error], [])
        track = next(track for track in result_project.tracks if track.name == "B-roll")
        inserts = [clip for clip in result_project.clips if clip.track_id == track.id]
        self.assertEqual(len(inserts), 2)
        self.assertTrue(all(clip.sound is False for clip in inserts), "B-roll never brings its own sound")
        self.assertEqual({item["licence"] for item in result_project.broll_inserts}, {"Pexels License"})
        same = [dict(item, source=dict(item["source"], path=stock[0]["source"]["path"])) for item in stock]
        twice = edit_compile._stock_steps(editor.project, same, [], 0, [], 60000, [])
        self.assertEqual(sum(1 for step in twice if step.cmd == "media.add"), 1, "One file: in the bin once")
        self.assertEqual(len({item["source_id"] for item in twice[-1].args["proposals"]}), 1)


def picture(path: Path, kind: str) -> Path:
    """Generated stand-ins: "scene" (a busy picture), "icon" (transparent, four coloured circles - the broken B-roll
    of the first proof run), "black", "flat", "tiny"."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    import random
    size = (60, 60) if kind == "tiny" else (900, 1200)
    image = QImage(*size, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0) if kind == "icon" else QColor({"black": "#050505", "flat": "#7a8a99"}.get(
        kind, "#406080")))
    painter = QPainter(image)
    painter.setPen(Qt.PenStyle.NoPen)
    if kind in ("scene", "tiny"):
        chance = random.Random(4)
        for _ in range(400):
            painter.setBrush(QColor(chance.randrange(256), chance.randrange(256), chance.randrange(256)))
            painter.drawRect(chance.randrange(size[0]), chance.randrange(size[1]), 80, 80)
    elif kind == "icon":
        for index, colour in enumerate(("#888888", "#d33", "#3c3", "#36d")):
            painter.setBrush(QColor(colour))
            painter.drawEllipse(100 + index * 180, 500, 120, 120)
    elif kind == "black":
        painter.setBrush(QColor("#d33"))
        painter.drawEllipse(400, 500, 120, 120)
    elif kind in ("greenscreen", "field"):
        # An unkeyed green screen (keying green, a red SUBSCRIBE button, a cursor) / a real field of grass (darker,
        # mixed greens and browns, under a sky).
        if kind == "greenscreen":
            image.fill(QColor("#00d43a"))
            painter.setBrush(QColor("#e02020"))
            painter.drawRoundedRect(250, 520, 400, 120, 20, 20)
            painter.setBrush(QColor("#ffffff"))
            painter.drawRect(560, 600, 30, 50)
        else:
            chance = random.Random(7)
            painter.setBrush(QColor("#8fb8e0"))
            painter.drawRect(0, 0, 900, 450)
            for _ in range(900):
                painter.setBrush(QColor(chance.randrange(40, 110), chance.randrange(80, 150), chance.randrange(20, 60)))
                painter.drawRect(chance.randrange(900), 450 + chance.randrange(750), 40, 40)
    painter.end()
    image.save(str(path))
    return path


class PhotoCheckTests(unittest.TestCase):
    """The first proof run (1 Dec 2026): a stock "photo" was a transparent icon that showed as a black frame with
    four circles; the review had to remove it. Such pictures are refused and the next result is tried."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-photo-"))

    def test_icons_black_flat_and_tiny_pictures_are_refused_a_scene_is_kept(self):
        self.assertEqual(stock_broll.photo_problem(picture(self.folder / "scene.png", "scene")), "")
        for kind, words in (("icon", "transparent"), ("black", "mostly black"), ("flat", "flat colour"),
                            ("tiny", "too small")):
            self.assertIn(words, stock_broll.photo_problem(picture(self.folder / f"{kind}.png", kind)), kind)
        self.assertIn("cannot be read", stock_broll.photo_problem(self.folder / "missing.png"))

    def test_a_green_screen_is_no_b_roll_but_a_green_field_is(self):
        # Proof run 7 (4 Dec 2026): "video editing timeline computer" came as an unkeyed green screen with a
        # SUBSCRIBE button and a cursor, on the screen for 3 s.
        self.assertIn("green screen", stock_broll.photo_problem(picture(self.folder / "gs.png", "greenscreen")))
        self.assertEqual(stock_broll.photo_problem(picture(self.folder / "field.png", "field")), "")
        clip = self.folder / "gs.mp4"
        import subprocess
        from media_engine import discover_tools
        subprocess.run([discover_tools()[0], "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=0x00d43a:s=640x360:d=2", "-pix_fmt", "yuv420p", "-y", str(clip)], check=True,
                       capture_output=True)
        self.assertIn("green screen", stock_broll.video_problem(clip))
        self.assertTrue(stock_broll.not_footage(result("pixabay", "gs", "video", title="subscribe, button, "
                                                                                          "green screen, youtube")))
        self.assertTrue(stock_broll.not_footage(result("pexels", "gs", "video", title="",
                                                       url="https://www.pexels.com/video/chroma-key-laptop-1/")))
        self.assertFalse(stock_broll.not_footage(result("pixabay", "ok", "video", title="editor, laptop, timeline")))

    def test_fetch_skips_a_broken_photo_and_uses_the_next_result(self):
        folder = self.folder

        class Pictures:
            needs_key = False

            def __init__(self):
                self.answers = [result("openverse", "icon", "photo", width=900, height=1200),
                                result("openverse", "scene", "photo", width=900, height=1200)]

            def search(self, transport, query, kind, limit, key=""):
                return list(self.answers) if kind == "photo" else []

            def download(self, transport, item, target, key=""):
                picture(Path(target), item["id"])
                return Path(target)
        source = Pictures()
        empty = types.SimpleNamespace(needs_key=True, search=lambda *a, **k: [])
        hub = types.SimpleNamespace(BY_ID={"openverse": source, "wikimedia": empty, "pexels": empty,
                                           "pixabay": empty}, Transport=lambda agent: object())
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub), \
                mock.patch.object(stock_broll, "PHOTO_SOURCES", ("openverse",)):
            made, notes = stock_broll.fetch([{"at": "0:13", "query": "watching tutorial on laptop"}],
                                            folder / "data", vertical=True, keys={}, policy=Policy())
        self.assertEqual([item["asset_id"] for item in made], ["openverse:scene"])
        source.answers = [result("openverse", "icon", "photo")]
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub), \
                mock.patch.object(stock_broll, "PHOTO_SOURCES", ("openverse",)):
            made, notes = stock_broll.fetch([{"at": "0:13", "query": "laptop desk"}], folder / "data2",
                                            vertical=True, keys={}, policy=Policy())
        self.assertEqual(made, [])
        # Saved as a .jpg the icon loses its transparency: it is then "mostly black" - refused either way.
        self.assertRegex(" ".join(notes), r'No usable B-roll found for "laptop desk" \(0:13\): mostly (black|transp)')


class WordMatchTests(unittest.TestCase):
    """The second proof run (2 Dec 2026, his mark 4/10, "no B-rolls"): the first result with the right shape was taken,
    so "watching tutorial laptop" came as "Diy miniature Doll laptop bag". Now the result whose tags hold the
    query's words wins, and with a video key a moment no video or photo matches is left out, never a random photo."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-words-"))
        cls.clip = cls.folder / "shot.mp4"
        ffmpeg, _probe = discover_tools()
        subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc2=s=270x480:r=30:d=6", "-c:v", "libx264", "-preset", "ultrafast", str(cls.clip)],
                       check=True, capture_output=True, timeout=120, creationflags=NO_WINDOW)

    def hub(self, answers_by_source):
        sources = {ident: FakeSource(ident, ident in ("pexels", "pixabay"), answers_by_source.get(ident, {}),
                                     self.clip)
                   for ident in ("pexels", "pixabay", "openverse", "wikimedia")}
        return types.SimpleNamespace(BY_ID=sources, Transport=lambda agent: object()), sources

    def find(self, answers, query, keys, **options):
        hub, sources = self.hub(answers)
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            found = stock_broll.find(query, vertical=True, keys=keys, transport=object(), **options)
        return (found or {}).get("id"), sources

    def test_an_islamic_video_never_gets_another_faith_s_symbols(self):
        # Proof run 7 (4 Dec 2026): "hands raised prayer silhouette" came as a candle in cupped hands; Claude's
        # review removed it: "candle imagery is out of place in this Islamic talk".
        candle = result("pixabay", "candle", "video", title="hands, prayer, candle, hope, faith")
        hands = result("pixabay", "hands", "video", title="hands, raised, sky")
        answers = {"pixabay": {"video": [candle, hands]}}
        chosen, _sources = self.find(answers, "hands raised prayer silhouette", {"pixabay": "k"}, islamic=True)
        self.assertEqual(chosen, "hands")
        chosen, _sources = self.find(answers, "hands raised prayer silhouette", {"pixabay": "k"})
        self.assertEqual(chosen, "candle", "another video: the best words win, as before")
        # Whole words only: "across" or "crossing" is no cross.
        self.assertFalse(stock_broll.not_islamic({"title": "people crossing a road across the city"}))
        self.assertTrue(stock_broll.not_islamic({"url": "https://pixabay.com/videos/church-bells-1234/"}))

    def test_a_green_screen_piece_is_never_chosen_even_when_its_words_match_best(self):
        piece = result("pixabay", "piece", "video", title="video editing, timeline, computer, green screen, subscribe")
        scene = result("pixabay", "scene", "video", title="computer, editing")
        chosen, _sources = self.find({"pixabay": {"video": [piece, scene]}}, "video editing timeline computer",
                                     {"pixabay": "k"})
        self.assertEqual(chosen, "scene")

    def test_the_clip_that_matches_the_words_wins_over_a_better_shaped_one(self):
        doll = result("pixabay", "doll", "video", title="diy, miniature, doll, laptop bag")
        right = result("pixabay", "right", "video", width=1920, height=1080, duration_ms=40000,
                       title="laptops, watching, tutorial, online")
        chosen, _sources = self.find({"pixabay": {"video": [doll, right]}}, "watching tutorial on laptop",
                                     {"pixabay": "k"})
        self.assertEqual(chosen, "right", "three words beat one, even the wrong shape and length")
        # Pexels videos have no title: the words of their page link count.
        typing = result("pexels", "typing", "video", title="Pexels video 3195394",
                        url="https://www.pexels.com/video/woman-watching-a-tutorial-on-her-laptop-3195394/")
        chosen, _sources = self.find({"pexels": {"video": [typing]}, "pixabay": {"video": [doll]}},
                                     "watching tutorial on laptop", {"pexels": "k", "pixabay": "k"})
        self.assertEqual(chosen, "typing")
        # The same words: the frame's shape, then the length (4-20 s is best).
        tall_long = result("pixabay", "tall_long", "video", title="city night", duration_ms=90000)
        wide = result("pixabay", "wide", "video", width=1920, height=1080, title="city night")
        tall = result("pixabay", "tall", "video", title="city at night")
        chosen, _sources = self.find({"pixabay": {"video": [wide, tall_long, tall]}}, "city night", {"pixabay": "k"})
        self.assertEqual(chosen, "tall")
        # No key: a photo whose words match wins over the first source's photo that holds none of them.
        chosen, _sources = self.find({"openverse": {"photo": [result("openverse", "bag", "photo", title="Doll bag")]},
                                      "wikimedia": {"photo": [result("wikimedia", "desk", "photo",
                                                                     title="A laptop on a desk")]}},
                                     "laptop desk", {})
        self.assertEqual(chosen, "desk")

    def test_with_a_video_key_never_a_random_photo(self):
        wrong_video = result("pixabay", "sea", "video", title="sea, waves, beach")
        random_photo = result("openverse", "cat", "photo", width=900, height=1200, title="A cat on a sofa")
        answers = {"pixabay": {"video": [wrong_video]}, "openverse": {"photo": [random_photo]}}
        hub, _sources = self.hub(answers)
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            made, notes = stock_broll.fetch([{"at": "0:15", "query": "stack of coins"}], self.folder / "d1",
                                            vertical=True, keys={"pixabay": "k"}, policy=Policy())
        self.assertEqual(made, [], "no word matches: nothing, never a random photo or video")
        self.assertIn("No fitting stock video for \"stack of coins\" (0:15); left for an animation.", notes)
        # A photo whose words match is used when no video matches; a too small one (500 x 333) is not even fetched.
        small = result("openverse", "small", "photo", width=500, height=333, title="Stack of coins")
        coins = result("openverse", "coins", "photo", width=900, height=1200, title="Gold coins stacked")
        answers["openverse"] = {"photo": [small, random_photo, coins]}
        hub, sources = self.hub(answers)
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            made, notes = stock_broll.fetch([{"at": "0:15", "query": "stack of coins"}], self.folder / "d2",
                                            vertical=True, keys={"pixabay": "k"}, policy=Policy())
        self.assertEqual([item["asset_id"] for item in made], ["openverse:coins"])
        # Without any video key the old photo path stays: the free source's photo, even with no word matching.
        hub, _sources = self.hub({"openverse": {"photo": [random_photo]}})
        with mock.patch.object(stock_broll, "hub_sources", return_value=hub):
            made, notes = stock_broll.fetch([{"at": "0:15", "query": "stack of coins"}], self.folder / "d3",
                                            vertical=True, keys={}, policy=Policy())
        self.assertEqual([item["asset_id"] for item in made], ["openverse:cat"])

    def test_simple_forms_of_words_match(self):
        self.assertEqual(stock_broll.matched_words("laptops studies watching", {"title": "laptop, study, watch"}), 3)
        self.assertEqual(stock_broll.matched_words("on the laptop", {"title": "the bag on a shelf"}), 0,
                         "small words never count")


class DesignChoiceTests(unittest.TestCase):
    def test_the_design_names_b_roll_and_a_caption_style(self):
        schema = edit_design.schema()["properties"]
        self.assertIn("word_pop", schema["caption_style"]["enum"])
        self.assertEqual(schema["broll"]["maxItems"], edit_design.MAX_BROLL)
        answer = {"explain": "x", "style": "talking_head_motion_short", "graphics": "heavy", "energy": "", "mood": "",
                  "captions": True, "colour": True, "voice_clean": True, "transitions": False, "animations": [],
                  "title": "", "motion_look": "", "caption_style": "karaoke",
                  "broll": [{"at": "0:12", "words": "coins", "query": "stack of coins", "why": "money"},
                            {"at": "0:20", "words": "", "query": "", "why": "no search"}]}
        design = edit_design.read(answer)
        self.assertEqual(design.caption_style, "karaoke")
        self.assertEqual([item["query"] for item in design.broll], ["stack of coins"])
        self.assertEqual(edit_design.read({**answer, "caption_style": "comic_sans"}).caption_style, "")

    def test_the_compiled_captions_take_the_chosen_style(self):
        editor = talk_project()
        brief = edit_brief.build_brief(editor.project, parse_instruction("calm bayan with captions"))
        playbook = edit_compile.load_playbook(brief.style)
        made = edit_compile.compile_plan(editor.project, brief, playbook,
                                         edit_compile.default_choices(brief, playbook), instruction=brief.instruction)
        styles = [step.args["style"] for step in made.steps if step.cmd == "captions.apply_style"]
        self.assertEqual(styles, ["calm_bayan"])
        self.assertNotIn("captions.emphasise", [step.cmd for step in made.steps], "The style marks its key words")
        design = edit_design.Design("x", brief.style, "heavy", caption_style="bold_caps")
        chosen = edit_compile.compile_plan(editor.project, brief, playbook,
                                           edit_compile.default_choices(brief, playbook), design=design)
        self.assertEqual([step.args["style"] for step in chosen.steps if step.cmd == "captions.apply_style"],
                         ["bold_caps"], "Claude's choice wins")

    def test_claude_is_offered_every_content_piece_not_only_b1v03(self):
        pieces = edit_design.pieces()
        self.assertIn("overlay.timer_ring", pieces)
        self.assertIn("moment.value_ring", pieces)
        self.assertFalse({"overlay.text_pop", "overlay.light_sweep", "overlay.hadith_card"} & set(pieces))


if __name__ == "__main__":
    unittest.main()
