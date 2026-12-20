"""The UI animations of OWNER_REQUESTS 114 (motion_presets.UI_PRESETS): every graphic.insert_motion_overlay UI preset
makes a valid plan in English and Urdu, draws where it should, moves in the measured way (pills after the object,
steps lighting in turn, a number that slams or counts, icons dimming, phrases one after another, words growing,
strokes drawn on), is refused over a protected part and draws fast; the 3D objects and the falling-asset videos
of the motion asset library; the renderer's movie layer and blur; the name tag kept as a library template."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtWidgets import QApplication

import command_catalog
import fonts
import media_engine
import motion_assets
import motion_look
import motion_overlay
import motion_presets
import overlay_renderer
from project import Editor, Project
from template_format import MemoryTemplateStore

W, H, FPS = 540, 960, 30
LOOK = motion_look.look(motion_look.DEFAULT_LOOK)
ACCENT = motion_presets._soft(LOOK.palette["accent"])  # The UI animations' softer accent
QUOTATION = "إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ"
STAR = "cutroom:test-star"
_SAVED = []


def setUpModule():
    _SAVED.append(fonts.state())


def tearDownModule():
    overlay_renderer.clear_frame_cache()
    motion_presets._MEASURED.clear()
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it (the leak guard counts it).


def drawn(frame: np.ndarray, x: float, y: float, radius: int = 6) -> bool:
    x, y = int(round(x)), int(round(y))
    patch = frame[max(0, y - radius):y + radius + 1, max(0, x - radius):x + radius + 1, 3]
    return bool((patch > 0).any())


def accent_mask(frame: np.ndarray, colour: str = ACCENT) -> np.ndarray:
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return ((frame[:, :, 3] > 200) & (abs(frame[:, :, 0].astype(int) - r) < 40)
            & (abs(frame[:, :, 1].astype(int) - g) < 40) & (abs(frame[:, :, 2].astype(int) - b) < 40))


def layer(plan: dict, ident: str) -> dict:
    return next(item for item in plan["layers"] if item["id"] == ident)


# Each preset: its English and Urdu arguments, a time when it is all on screen, and a place it draws (shares).
CASES = {
    "object_sticker": ({"asset_id": "fluent-3d:hot-beverage", "items": ["More energy", "Stay focused"]},
                       {"asset_id": "fluent-3d:hot-beverage", "items": ["زیادہ توانائی", "توجہ"]}, 1800, (0.5, 0.68)),
    "progress_line": ({"title": "Clarity", "value": 0.96}, {"title": "وضاحت", "value": 0.62}, 1800, (0.5, 0.1)),
    "timer_ring": ({"text": "60s", "title": "One minute"}, {"text": "صبر", "title": "ایک منٹ"}, 1500, (0.5, 0.15)),
    "step_counter": ({"items": ["Wake up", "Pray", "Read"]}, {"items": ["فجر", "قرآن", "ذکر"]}, 2500, (0.5, 0.56)),
    "number_ring": ({"text": "300", "title": "You made"}, {"text": "70%", "title": "لوگ نہیں جانتے"}, 1500,
                    (0.5, 0.2)),
    "icon_row": ({"asset_ids": [STAR, STAR, STAR], "items": ["Home", "Study", "Time"]},
                 {"asset_ids": [STAR, STAR, STAR], "items": ["گھر", "علم", "وقت"]}, 2400, (0.5, 0.76)),
    "orbit_icons": ({"asset_ids": [STAR, STAR, STAR, STAR], "text": "Five habits", "title": "that last"},
                    {"text": "پانچ عادتیں", "title": "جو زندگی بدل دیں"}, 2000, (0.5, 0.095)),  # The orbit's top
    "echo_stack": ({"text": "clearer"}, {"text": "صبر"}, 1500, (0.5, 0.6)),
    "text_sequence": ({"items": ["emotional", "overwhelmed"]}, {"items": ["پریشان", "پرسکون"]}, 2400, (0.5, 0.6)),
    "word_wall": ({"items": ["Patience", "Prayer", "Charity", "Truth"]}, {"items": ["صبر", "شکر", "دعا", "توبہ"]},
                  2600, (0.5, 0.55)),
    "cross_out": ({"text": "$300"}, {"text": "غلط"}, 1500, (0.5, 0.5)),
    "name_tag_sticker": ({"text": "Ahmed Raza", "title": "Guest speaker"}, {"text": "احمد رضا", "title": "مہمان"},
                         1500, (0.5, 0.72)),
    "falling_assets": ({"mode": "petals"}, {"mode": "light"}, 1500, (0.5, 0.5)),
}


class UICase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        motion_overlay.attach(Editor)
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-ui-presets-"))
        cls.video = cls.folder / "talk.mp4"
        ffmpeg = media_engine.discover_tools()[0]
        subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x2a8040:s={W}x{H}:r={FPS}:d=4",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "4", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", str(cls.video)], check=True)
        cls.probed = media_engine.probe_media(cls.video)

    @classmethod
    def tearDownClass(cls):
        overlay_renderer.clear_frame_cache()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="case-", dir=self.folder))
        self.editor = Editor(Project.new("UI presets"))
        self.editor.set_sequence_settings(width=W, height=H, fps=FPS)
        self.editor.motion_asset_library = motion_assets.fixture_library(self.work / "data")
        self.talk = self.editor.add_source(self.probed)
        self.clip = self.editor.add_clip(self.talk, "v1", start_ms=0, in_ms=0, duration_ms=4000)

    def tearDown(self):
        overlay_renderer.clear_frame_cache()

    def place(self, preset, start_ms=0, duration_ms=3000, **options) -> dict:
        placed = self.editor.insert_motion_overlay(preset, start_ms=start_ms, duration_ms=duration_ms, **options)
        return self.editor.project.source(placed["source_id"]).graphic.overlay

    def words(self, preset, **options) -> dict:
        """The placed plan without the dark shades drawn under light words (motion_overlay.legible, 1 Dec 2026;
        tests/test_legible_text.py): these tests count and time the preset's own words."""
        plan = self.place(preset, **options)
        return {**plan, "layers": [item for item in plan["layers"] if not item["id"].endswith("-shade")]}


class EveryUIPresetTests(UICase):
    def test_each_preset_makes_a_valid_plan_in_english_and_urdu_and_draws_where_it_should(self):
        self.assertEqual(set(CASES), set(motion_presets.UI_PRESETS))
        for preset, (english, urdu, at, (sx, sy)) in CASES.items():
            for language, options in (("en", english), ("ur", urdu)):
                with self.subTest(preset=preset, language=language):
                    plan = self.place(preset, **options)
                    overlay_renderer.validate_plan(plan)
                    frame = overlay_renderer.render_frame(plan, at)
                    if preset == "word_wall":  # A list starts on the left (Urdu: the right).
                        sx = 0.85 if language == "ur" else 0.15
                    if preset == "falling_assets":  # Pieces fall over the whole frame.
                        self.assertGreater(int((frame[:, :, 3] > 0).sum()), 200)
                    else:
                        self.assertTrue(drawn(frame, sx * W, sy * H, 50), "Drawn at the preset's own place")
                        self.assertFalse(drawn(frame, 2, H - 3, 1), "The footage shows around it")
                    texts = [item for item in plan["layers"] if item["kind"] == "text"]
                    if language == "ur" and preset not in ("cross_out", "falling_assets"):
                        urdu_texts = [item for item in texts if motion_look.is_urdu_or_arabic(item["text"])]
                        self.assertTrue(urdu_texts and all("stroke" in item for item in urdu_texts),
                                        "Urdu in the look's Nastaliq with its stroke")
                        wanted = {options.get("text"), options.get("title"), *options.get("items", ())} - {None}
                        self.assertTrue(wanted & {item["text"] for item in texts}, "Urdu kept as written")
                    self.assertLessEqual(len(plan["layers"]), overlay_renderer.MAX_LAYERS)
            self.editor.undo()

    def test_entrances_and_exits_keep_the_measured_timing(self):
        for preset, (english, _urdu, _at, _place) in CASES.items():
            with self.subTest(preset=preset):
                plan = self.place(preset, duration_ms=3000, **english)
                fades = [item["transform"]["opacity"] for item in plan["layers"]
                         if isinstance(item.get("transform", {}).get("opacity"), list)]
                self.assertTrue(fades)
                for keys in fades:
                    self.assertLessEqual(keys[0]["t"] if keys[0]["v"] > 0 else keys[1]["t"], 400, "In in 400 ms")
                    if keys[-1]["v"] == 0.0 and len(keys) > 2:
                        self.assertLessEqual(keys[-1]["t"] - keys[-2]["t"], 300, "Out in 300 ms or less")

    def test_never_over_a_protected_part(self):
        self.editor.set_source_protected_ranges(self.talk, [[1000, 2000]])
        before = self.editor.project.to_dict()
        for preset, (english, _urdu, _at, _place) in CASES.items():
            with self.subTest(preset=preset), self.assertRaisesRegex(ValueError, "protected part"):
                self.editor.insert_motion_overlay(preset, start_ms=500, duration_ms=1000, **english)
        self.assertEqual(self.editor.project.to_dict(), before)
        self.place("number_ring", start_ms=2000, duration_ms=1500, text="7")

    def test_wrong_requests_say_why(self):
        for args, words in (
                ({"preset": "object_sticker"}, "needs its object"),
                ({"preset": "object_sticker", "asset_id": STAR}, "takes a png"),
                ({"preset": "icon_row", "asset_ids": [STAR]}, "3-6 icons"),
                ({"preset": "icon_row", "asset_ids": [STAR] * 7}, "3-6 icons"),
                ({"preset": "pill_label", "text": "Hi", "asset_ids": [STAR]}, "takes no asset_ids"),
                ({"preset": "pill_label", "text": "Hi", "value": 0.5}, "takes no asset_ids, value or blur"),
                ({"preset": "cross_out", "text": "old", "blur": 0.5}, "takes no blur"),
                ({"preset": "icon_row", "asset_ids": [STAR] * 3, "value": 0.5}, "takes no value"),
                ({"preset": "progress_line", "value": 1.5}, "from 0 to 1"),
                ({"preset": "word_wall", "items": [f"w{n}" for n in range(13)]}, "at most 12"),
                ({"preset": "word_wall", "items": ["one"]}, "2-12 words"),
                ({"preset": "text_sequence", "items": ["only"]}, "2-4 phrases"),
                ({"preset": "echo_stack"}, "needs the phrase"),
                ({"preset": "echo_stack", "text": QUOTATION}, "Arabic quotation"),
                ({"preset": "word_wall", "items": ["Sabr", QUOTATION]}, "Arabic quotation"),
                ({"preset": "number_ring"}, "needs the number"),
                ({"preset": "name_tag_sticker", "text": "Ali", "mode": "shout"}, "mode is one of"),
                ({"preset": "timer_ring", "items": ["a"]}, "takes no items"),
                ({"preset": "falling_assets", "asset_id": STAR}, "takes a mp4 or webm"),
                ({"preset": "step_counter", "image": "x.png"}, "takes no image")):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, words):
                self.editor.insert_motion_overlay(**args)

    def test_the_catalog_names_every_preset_and_mode(self):
        entry = next(item for item in command_catalog.ENTRIES if item["id"] == "graphic.insert_motion_overlay")
        self.assertEqual(set(entry["ranges"]["preset"]["choices"]), set(motion_overlay.PRESETS))
        modes = {mode for options in motion_presets.MODES.values() for mode in options}
        self.assertLessEqual(modes, set(entry["ranges"]["mode"]["choices"]))
        for preset in motion_presets.UI_PRESETS:
            self.assertIn(preset, entry["description"])
        self.assertEqual((entry["ranges"]["value"], entry["ranges"]["blur"]),
                         ({"minimum": -1, "maximum": 6}, {"minimum": 0, "maximum": 1}))

    def test_presets_draw_fast_at_1080_by_1920(self):
        speeds = {}
        library = motion_assets.fixture_library(self.work / "speed")
        for preset, (english, _urdu, _at, _place) in CASES.items():
            options = dict(english)
            ids = options.pop("asset_ids", [])
            asset_id = options.pop("asset_id", "")
            assets = [motion_overlay._library_asset(self.editor, ident, ("svg", "png"), preset) for ident in ids]
            if asset_id:
                asset = motion_overlay._library_asset(self.editor, asset_id, ("png",), preset)
            elif preset == "falling_assets":
                asset = motion_overlay._library_asset(self.editor, motion_presets.FALLING_ASSETS["petals"],
                                                      ("webm",), preset)
            else:
                asset = None
            plan = motion_overlay.build_plan(preset, 1080, 1920, FPS, 1000, asset=asset, assets=assets, **options)
            drawer = overlay_renderer.OverlayDrawer(overlay_renderer.compile_plan(plan), threads=1)
            out = np.empty((1920, 1080, 4), np.uint8)
            began = time.perf_counter()
            count = overlay_renderer.frame_count(drawer.plan)
            for index in range(count):
                drawer.draw(index, out)
            speeds[preset] = count / (time.perf_counter() - began)
            drawer.close()
        del library
        slow = {preset: round(fps, 1) for preset, fps in speeds.items() if fps < 4}
        self.assertFalse(slow, f"One drawing process draws at least 4 frames a second (measured {speeds})")


class ObjectAndUITests(UICase):
    def test_the_object_floats_on_its_shape_and_its_labels_pop_in_after_it(self):
        plan = self.place("object_sticker", asset_id="fluent-3d:light-bulb", items=["Idea", "Focus", "Calm"],
                          mode="square")
        obj = layer(plan, "object")
        self.assertEqual(obj["kind"], "sprite")
        self.assertIn("fluent-3d", Path(obj["file"]).parts[-2])
        ys = [key["v"] for key in obj["transform"]["y"]]
        self.assertGreater(len(set(ys)), 3, "The object floats up and down")
        self.assertEqual(layer(plan, "ground")["shape"], "rect", "mode square: a rounded square")
        pills = [item for item in plan["layers"] if item["id"].endswith("-pill")]
        self.assertEqual(len(pills), 3)
        self.assertTrue(all(item["start_ms"] > obj["start_ms"] for item in pills), "Labels after the object")
        order = [item["id"] for item in plan["layers"]]
        self.assertLess(order.index("label2-pill"), order.index("object"), "The second label sits behind it")
        self.assertGreater(order.index("label1-pill"), order.index("object"))
        urdu = motion_overlay.build_plan("object_sticker", W, H, FPS, 3000, asset=obj and {
            "path": obj["file"], "format": "png"}, items=["توجہ"])
        self.assertLess(layer(urdu, "label1-pill")["transform"]["x"][-1]["v"], W / 2, "Urdu labels on the left")

    def test_a_progress_bar_fills_to_its_value_and_counts_its_percent(self):
        plan = self.place("progress_line", title="Clarity", value=0.96)
        fill = layer(plan, "fill")
        self.assertEqual(fill["transform"]["draw"][-1]["v"], 0.96)
        self.assertLessEqual(fill["transform"]["draw"][-1]["t"], 1300)
        percents = [item["text"] for item in plan["layers"] if item["id"].startswith("percent")]
        self.assertEqual((percents[0], percents[-1]), ("0%", "96%"))
        urdu = self.place("progress_line", title="وضاحت", value=0.5)
        half = overlay_renderer.render_frame(urdu, 2000)
        xs = np.nonzero(accent_mask(half).any(axis=0))[0]
        self.assertGreater(xs.min(), W / 2 - 60, "Urdu fills from the right")
        thin = self.place("progress_line", mode="thin")
        draw = layer(thin, "fill")["transform"]["draw"]
        self.assertEqual(draw[-1]["v"], 1.0)
        self.assertGreaterEqual(draw[-1]["t"], 2500, "A thin line fills over the whole time")

    def test_a_timer_ring_fills_over_the_time_and_counts_down(self):
        plan = self.place("timer_ring", text="60s", duration_ms=3000)
        draw = layer(plan, "progress")["transform"]["draw"]
        self.assertEqual((draw[-1]["v"], draw[-1]["t"]), (1.0, 3000 - motion_presets.EXIT_MS))
        down = self.words("timer_ring", mode="countdown", duration_ms=3000)
        seconds = [item["text"] for item in down["layers"] if item["id"].startswith("second")]
        self.assertEqual(seconds, ["00:03", "00:02", "00:01"])
        english = layer(plan, "progress")["path"]
        urdu = layer(self.place("timer_ring", text="صبر"), "progress")["path"]
        self.assertGreater(english[1][2], english[0][2], "Clockwise")
        self.assertLess(urdu[1][2], urdu[0][2], "Urdu: the other way round")

    def test_steps_light_up_in_turn_and_mode_current_lights_the_earlier_ones_at_once(self):
        plan = self.place("step_counter", items=["One", "Two", "Three", "Four"], duration_ms=4000)
        lit = [layer(plan, f"step{n}-lit")["start_ms"] for n in range(1, 5)]
        self.assertEqual(lit, sorted(lit))
        self.assertTrue(all(b - a >= 300 for a, b in zip(lit, lit[1:])), lit)
        labels = [item["text"] for item in plan["layers"] if item["id"].endswith("-label")]
        self.assertEqual(labels, ["ONE", "TWO", "THREE", "FOUR"])
        current = self.place("step_counter", mode="current", value=2)
        self.assertEqual(layer(current, "step1-lit")["start_ms"], 0)
        self.assertGreater(layer(current, "step2-lit")["start_ms"], 0)
        self.assertNotIn("step3-lit", [item["id"] for item in current["layers"]])
        urdu = self.place("step_counter", items=["فجر", "قرآن", "ذکر"])
        self.assertGreater(layer(urdu, "step1-node")["transform"]["x"], W / 2, "Urdu steps start on the right")

    def test_a_number_slams_in_or_counts_up_inside_its_ring(self):
        plan = self.place("number_ring", text="300", value=0.8)
        number = layer(plan, "number")
        self.assertGreater(number["transform"]["scale"][0]["v"], 1.5, "It slams in from large")
        self.assertEqual(layer(plan, "arc")["transform"]["draw"][-1]["v"], 0.8)
        count = self.words("number_ring", text="1,250", mode="count")
        shown = [item["text"] for item in count["layers"] if item["id"].startswith("count")]
        self.assertEqual((shown[0], shown[-1]), ("0", "1,250"))
        self.assertEqual(len(shown), len(set(shown)))
        self.assertEqual(motion_presets._count_texts("70%")[-1], "70%")
        self.assertEqual(motion_presets._count_texts("no number"), ["no number"])

    def test_icons_pop_in_one_by_one_and_the_earlier_ones_dim(self):
        plan = self.place("icon_row", asset_ids=[STAR, STAR, STAR, STAR], duration_ms=3000)
        tiles = [item for item in plan["layers"] if item["id"].endswith("-tile")]
        starts = [item["start_ms"] for item in tiles]
        self.assertEqual(starts, sorted(starts))
        self.assertEqual(len(set(starts)), 4)
        first, last = tiles[0]["transform"]["opacity"], tiles[-1]["transform"]["opacity"]
        self.assertIn(0.42, [key["v"] for key in first], "The first icon dims when the next comes")
        self.assertNotIn(0.42, [key["v"] for key in last], "The last one stays bright")
        icon = layer(plan, "icon1-icon")
        self.assertEqual((icon["kind"], icon["color"]), ("svg", LOOK.palette["text"]))
        grid = self.place("icon_row", asset_ids=[STAR] * 6, mode="grid")
        ys = {round(item["transform"]["y"]) for item in grid["layers"] if item["id"].endswith("-tile")}
        self.assertEqual(len(ys), 2, "Six icons in a grid: two rows")

    def test_orbit_icons_line_up_with_the_speaker_circle_and_turn(self):
        plan = self.place("orbit_icons", asset_ids=[STAR, STAR, STAR])
        stage, _move = motion_presets.layout_plan("speaker_circle", W, H, FPS, 3000, LOOK)
        ring = layer(stage, "ring")
        orbit = layer(plan, "orbit")
        self.assertEqual((orbit["transform"]["x"], orbit["transform"]["y"]),
                         (ring["transform"]["x"], ring["transform"]["y"]), "One middle")
        self.assertGreater(max(point[1] for point in orbit["path"] if len(point) > 1) / 2,
                           max(point[1] for point in ring["path"] if len(point) > 1) / 2 if ring["kind"] == "shape"
                           and ring["shape"] == "path" else ring["width"] / 2, "The orbit is outside the circle")
        xs = [key["v"] for key in layer(plan, "badge1-disc")["transform"]["x"]]
        self.assertGreater(max(xs) - min(xs), 5, "The badges move round the ring")
        dots = self.place("orbit_icons", mode="ring")
        ids = [item["id"] for item in dots["layers"]]
        self.assertIn("ring", ids)
        self.assertEqual(sum(1 for ident in ids if ident.endswith("-dot")), 5, "No icons: five coloured dots")
        wide = motion_presets.orbit_centre(1920, 1080)
        self.assertEqual(wide[:2], (0.27, 0.5))

    def test_the_echo_stack_keeps_the_middle_sharp_and_fades_the_copies(self):
        plan = self.place("echo_stack", text="clearer", mode="blur")
        sharp = layer(plan, "phrase")
        copies = [item for item in plan["layers"] if item["id"].startswith("echo")]
        self.assertEqual(len(copies), 4)
        self.assertTrue(all(item.get("blur", 0) > 0 for item in copies), "mode blur: the copies are blurred")
        self.assertNotIn("blur", sharp)
        peaks = sorted(max(key["v"] for key in item["transform"]["opacity"]) for item in copies)
        self.assertEqual(peaks, [0.16, 0.16, 0.42, 0.42])
        self.assertEqual(plan["layers"][-1]["id"], "phrase", "The sharp copy on top")
        plain = self.words("echo_stack", text="clearer")
        self.assertFalse(any("blur" in item for item in plain["layers"]))

    def test_phrases_follow_one_another_and_the_wall_grows(self):
        plan = self.place("text_sequence", items=["emotional", "overwhelmed"], duration_ms=3000)
        early = overlay_renderer.render_frame(plan, 900)
        late = overlay_renderer.render_frame(plan, 2400)
        first, second = layer(plan, "phrase1"), layer(plan, "phrase2")
        self.assertEqual(second["start_ms"], 1500)
        self.assertLessEqual(first["start_ms"] + first["duration_ms"], second["start_ms"] + 200)
        self.assertGreater(int(accent_mask(late).sum()), int(accent_mask(early).sum()), "The last phrase in accent")
        stack = self.words("text_sequence", items=["clearer", "and", "clearer"], mode="stack")
        self.assertEqual([item["start_ms"] + item["duration_ms"] for item in stack["layers"]], [3000] * 3)
        wall = self.words("word_wall", items=[f"Word {n}" for n in range(1, 13)], mode="numbered", duration_ms=6000)
        words = [item for item in wall["layers"] if item["kind"] == "text" and not item["id"].endswith("-number")]
        self.assertEqual(len(words), 12)
        starts = [item["start_ms"] for item in words]
        self.assertEqual(starts, sorted(starts))
        numbers = [item for item in wall["layers"] if item["id"].endswith("-number")]
        self.assertTrue(all(item["start_ms"] == 0 for item in numbers), "The numbers are there first")
        self.assertEqual(len({round(item["transform"]["x"]) for item in numbers}), 2, "Twelve words: two columns")
        pills = self.place("word_wall", text="Sabr, Shukr, Dua", mode="pills")
        self.assertEqual(sum(1 for item in pills["layers"] if item["id"].endswith("-pill")), 3)

    def test_strokes_draw_on_over_the_word_urdu_from_the_right(self):
        plan = self.place("cross_out", text="$300", x=0.5, y=0.4)
        strokes = [item for item in plan["layers"] if item["id"].startswith("stroke")]
        self.assertEqual(len(strokes), 2)
        self.assertLess(strokes[0]["transform"]["draw"][-1]["t"], strokes[1]["transform"]["draw"][-1]["t"])
        frame = overlay_renderer.render_frame(plan, 1000)
        self.assertTrue(drawn(frame, W / 2, 0.4 * H, 8))
        urdu = self.place("cross_out", text="غلط", mode="strike")
        path = urdu["layers"][0]["path"]
        self.assertGreater(path[0][1], path[-1][-2], "Urdu strikes from the right")
        check = self.place("cross_out", text="صحیح", mode="check")
        tick = check["layers"][0]["path"]
        self.assertLess(tick[0][1], tick[-1][1], "A check mark is never mirrored")
        icon = self.place("cross_out", text="old", asset_id="fluent-3d:x-mark")
        self.assertEqual(icon["layers"][0]["kind"], "sprite")
        self.assertGreater(icon["layers"][0]["transform"]["scale"][0]["v"], 1.2, "The icon slams on")

    def test_the_name_tag_is_tilted_and_kept_as_a_library_template(self):
        self.editor.template_store = MemoryTemplateStore()
        plan = self.place("name_tag_sticker", text="Ahmed Raza", title="Guest speaker")
        tag = layer(plan, "tag")
        self.assertEqual(tag["transform"]["rotation"][-1]["v"], -4.0)
        self.assertEqual(tag["stroke"]["color"], "#ffffff")
        ids = self.editor.template_store.list() if hasattr(self.editor.template_store, "list") else []
        templates = [self.editor.template_store.get(item if isinstance(item, str) else item["id"]) for item in ids]
        tags = [template for template in templates if template["name"] == motion_presets.NAME_TAG_TEMPLATE]
        self.assertEqual(len(tags), 1)
        keys = {parameter["key"] for parameter in tags[0]["parameters"]}
        self.assertTrue({"name", "line"} <= keys)
        clip = self.editor.insert_template(tags[0]["id"], {"name": "Bilal", "line": "Imam"}, start_ms=0)
        self.assertTrue(clip)
        self.place("name_tag_sticker", text="Another name")
        again = self.editor.template_store.list()
        self.assertEqual(len(again), len(ids), "One library template for every name")
        urdu = layer(self.place("name_tag_sticker", text="احمد رضا"), "tag")
        self.assertEqual(urdu["transform"]["rotation"][-1]["v"], 4.0, "Urdu tilts the other way")


class PremiumLookTests(UICase):
    def test_the_premium_looks_are_complete_with_one_refined_accent(self):
        import colorsys
        for key in ("glass_blue", "warm_orange", "mono_gold", "fresh_green"):
            with self.subTest(look=key):
                look = motion_look.check(motion_look.look(key))
                self.assertEqual(set(look.palette), set(motion_look.PALETTE_ROLES))
                r, g, b = (int(look.palette["accent"][i:i + 2], 16) / 255 for i in (1, 3, 5))
                _h, s, v = colorsys.rgb_to_hsv(r, g, b)
                self.assertFalse(s > 0.88 and v > 0.85, "Never a pure saturated primary")
                self.assertEqual(motion_presets._soft(look.palette["accent"]), look.palette["accent"])
                self.assertLess(motion_look.luminance(look.palette["navy"]), 0.05, "Dark glass cards")
        self.assertEqual(motion_look.look("Glass Blue").palette["accent"], "#2f7bf6")
        self.assertEqual(motion_look.names()[0], "clean_cards")
        self.assertEqual(motion_look.look("clean_cards").palette["accent"], "#fb0000", "Clean Cards is unchanged")
        entry = next(item for item in command_catalog.ENTRIES if item["id"] == "graphic.insert_motion_overlay")
        self.assertEqual(set(entry["ranges"]["look"]["choices"]), {"", *motion_look.names()})

    def test_a_pure_red_accent_is_softened_and_pills_are_dark_glass(self):
        self.assertNotEqual(motion_presets._soft("#fb0000"), "#fb0000")
        plan = self.place("object_sticker", asset_id="fluent-3d:house", items=["Home"], look="glass_blue")
        pill = layer(plan, "label1-pill")
        self.assertTrue(pill["fill"].startswith(motion_look.look("glass_blue").palette["navy"]), "A glass pill")
        self.assertTrue(pill["stroke"]["color"].startswith("#2f7bf6"), "A thin accent border")
        self.assertIn("label1-dot", [item["id"] for item in plan["layers"]])
        red = self.place("number_ring", text="5")
        self.assertEqual(layer(red, "arc")["stroke"]["color"], ACCENT)
        self.assertNotEqual(ACCENT, "#fb0000")
        chosen = self.place("number_ring", text="5", color="#ff0000")
        self.assertEqual(layer(chosen, "arc")["stroke"]["color"], "#ff0000", "A colour asked for is kept")

    def test_headlines_high_cards_low_never_the_middle_of_the_frame(self):
        for preset, options in (("number_ring", {"text": "300"}), ("timer_ring", {"text": "60"}),
                                ("object_sticker", {"asset_id": "fluent-3d:house"}),
                                ("echo_stack", {"text": "clearer"}), ("word_wall", {"items": ["a", "b"]}),
                                ("text_sequence", {"items": ["a", "b"]}), ("step_counter", {})):
            with self.subTest(preset=preset):
                frame = overlay_renderer.render_frame(self.place(preset, **options), 1500)
                ys = np.nonzero(frame[:, :, 3].any(axis=1))[0]
                middle = (ys.min() + ys.max()) / 2 / H
                self.assertFalse(0.36 < middle < 0.56, f"Not over the face ({middle:.2f})")


class FallingAssetTests(UICase):
    def test_each_mode_uses_its_own_shipped_video(self):
        for mode, ident in motion_presets.FALLING_ASSETS.items():
            with self.subTest(mode=mode):
                plan = self.place("falling_assets", mode=mode)
                movie = plan["layers"][0]
                self.assertEqual(movie["kind"], "movie")
                record = motion_assets.MotionAssets(None).entry(ident)
                self.assertEqual(movie["key"], "alpha" if "alpha" in record["flags"] else "black")
                self.assertEqual(Path(movie["file"]).name, Path(record["file"]).name)
                self.assertGreaterEqual(movie["size"][0], W)
                self.assertGreaterEqual(movie["size"][1], H, "It covers the frame")
        soft = self.place("falling_assets", mode="petals", blur=0.5)
        self.assertAlmostEqual(soft["layers"][0]["blur"], 0.5 * 0.02 * W, places=1)

    def test_no_data_folder_still_finds_the_shipped_video(self):
        self.editor.motion_asset_library = motion_assets.MotionAssets(None)
        plan = self.place("falling_assets", mode="paper")
        self.assertTrue(Path(plan["layers"][0]["file"]).is_file())
        self.assertIn("cutroom-fx", Path(plan["layers"][0]["file"]).parts)

    def test_no_money_rain(self):
        found = motion_assets.MotionAssets(None).search("falling", category="particles", limit=50)
        self.assertTrue({"cutroom-fx:falling-paper", "cutroom-fx:falling-petals"} <= {item["id"] for item in found})
        self.assertFalse([item["id"] for item in found if {"money", "cash", "dollar"} & set(item.get("tags", []))])


class MovieLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.root = motion_assets.BUNDLED_ROOT / "cutroom-fx"

    def tearDown(self):
        overlay_renderer.clear_frame_cache()

    def movie(self, name, key, **extra):
        return {"width": 180, "height": 320, "fps": 30, "duration_ms": 8000,
                "layers": [{"id": "m", "kind": "movie", "file": str(self.root / name), "size": [180, 320],
                            "key": key, "duration_ms": 8000, **extra}]}

    def test_a_video_with_transparency_and_one_on_black_are_drawn(self):
        alpha = overlay_renderer.render_frame(self.movie("falling-petals.webm", "alpha"), 1000)
        coverage = (alpha[:, :, 3] > 0).mean()
        self.assertTrue(0.002 < coverage < 0.5, f"Petals cover part of the frame ({coverage:.3f})")
        light = overlay_renderer.render_frame(self.movie("floating-light.mp4", "black"), 1000)
        self.assertTrue(0.0005 < (light[:, :, 3] > 0).mean() < 0.5, "Black is see-through, the light is drawn")
        bright = light[light[:, :, 3] > 200]
        self.assertTrue(len(bright) and (bright[:, :3].min(axis=1) > 150).all(), "Light stays light")

    def test_it_loops_and_holds(self):
        plan = overlay_renderer.validate_plan(self.movie("falling-paper.webm", "alpha"))
        movie = plan["layers"][0]
        self.assertEqual((movie["movie_size"], movie["movie_frames"]), ([720, 1280], 120))
        self.assertEqual(overlay_renderer.movie_frame_index(movie, 4000), 0)
        self.assertEqual(overlay_renderer.movie_frame_index(movie, 4100), 3)
        held = {**movie, "loop": False}
        self.assertEqual(overlay_renderer.movie_frame_index(held, 7000), 119)
        a = overlay_renderer.render_frame(self.movie("falling-paper.webm", "alpha"), 500)
        b = overlay_renderer.render_frame(self.movie("falling-paper.webm", "alpha"), 4500)
        self.assertLess(np.abs(a.astype(int) - b.astype(int)).mean(), 2.0, "The loop starts again")
        jump_back = overlay_renderer.render_frame(self.movie("falling-paper.webm", "alpha"), 500)
        self.assertTrue(np.array_equal(a, jump_back))

    def test_wrong_movie_layers_say_why(self):
        bad = [({"key": "green"}, "key is alpha"), ({"blur": 500}, "blur"),
               ({"file": str(self.root / "missing.webm")}, "exists")]
        for extra, words in bad:
            with self.subTest(extra=extra), self.assertRaisesRegex(overlay_renderer.OverlayPlanError, words):
                overlay_renderer.validate_plan(self.movie("falling-petals.webm", **{"key": "alpha", **extra}))
        with self.assertRaisesRegex(overlay_renderer.OverlayPlanError, "no transparency"):
            overlay_renderer.validate_plan(self.movie("floating-light.mp4", "alpha"))

    def test_keyed_black_adds_light(self):
        rgb = np.zeros((2, 3, 3), np.uint8)
        rgb[0, 0] = (255, 255, 255)
        rgb[0, 1] = (128, 64, 0)
        rgb[0, 2] = (5, 5, 5)
        rgba = overlay_renderer.keyed_black(rgb)
        self.assertEqual(rgba[0, 0].tolist(), [255, 255, 255, 255])
        self.assertEqual(rgba[0, 2, 3], 0, "Compressed black is see-through")
        self.assertEqual(rgba[1, 1, 3], 0)
        self.assertEqual(rgba[0, 1, 0], 255, "The colour at full strength, its alpha the light")
        self.assertTrue(110 <= rgba[0, 1, 3] <= 128)

    def test_blur_softens_any_layer(self):
        base = {"width": 64, "height": 64, "fps": 10, "duration_ms": 100,
                "layers": [{"id": "dot", "kind": "shape", "shape": "rect", "width": 20, "height": 20,
                            "fill": "#ffffff", "duration_ms": 100, "transform": {"x": 32, "y": 32}}]}
        sharp = overlay_renderer.render_frame(base, 0)
        soft = overlay_renderer.render_frame({**base, "layers": [{**base["layers"][0], "blur": 4}]}, 0)
        partial = lambda frame: int(((frame[:, :, 3] > 0) & (frame[:, :, 3] < 250)).sum())  # noqa: E731
        self.assertGreater(partial(soft), partial(sharp) + 50)
        self.assertGreater(int((soft[:, :, 3] > 0).sum()), int((sharp[:, :, 3] > 0).sum()))


class AssetLibraryTests(unittest.TestCase):
    def test_the_3d_objects_ship_pinned_and_clean(self):
        catalog = motion_assets.load_catalog()["assets"]
        objects = [item for item in catalog if item["category"] == "object"]
        self.assertEqual(len(objects), 59)
        manifest = json.loads((motion_assets.BUNDLED_ROOT / "fluent-3d" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["pin"], motion_assets.FLUENT_EMOJI_PIN)
        for item in objects:
            with self.subTest(item=item["id"]):
                data = (motion_assets.BUNDLED_ROOT / item["file"]).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), item["sha256"])
                self.assertEqual(motion_assets.blocked_reason(item["id"].split(":", 1)[1]), "")
                self.assertEqual(motion_assets.licence_of(item)["licence"], "MIT")
                self.assertIn(motion_assets.FLUENT_EMOJI_PIN, item["page_url"])
        self.assertIn("MIT License", (motion_assets.BUNDLED_ROOT / "fluent-3d" / "LICENSE.txt").read_text())
        self.assertNotIn("fluent-3d:mosque", {item["id"] for item in objects})
        rebuilt = motion_assets.object_entries(manifest) + motion_assets.falling_entries()
        by_id = {item["id"]: item for item in catalog}
        self.assertEqual([motion_assets.expand(item) for item in rebuilt], [by_id[item["id"]] for item in rebuilt],
                         "The catalog's records are what the builders make")

    def test_objects_are_found_by_spoken_words_and_fetched_offline(self):
        library = motion_assets.MotionAssets(None)
        self.assertEqual(library.search("cup", category="object")[0]["id"], "fluent-3d:hot-beverage")
        self.assertIn("fluent-3d:house", [item["id"] for item in library.search("home", category="object")])
        with tempfile.TemporaryDirectory() as folder:
            cached = motion_assets.MotionAssets(folder, http=motion_assets.OfflineHttp())
            fetched = cached.fetch("fluent-3d:gem-stone")
            self.assertEqual(Path(fetched["path"]).suffix, ".png")
            self.assertEqual(fetched["licence"], "MIT")
            video = cached.fetch("cutroom-fx:floating-light")
            self.assertEqual(Path(video["path"]).suffix, ".mp4")
            self.assertEqual(Path(cached.fetch("cutroom-fx:falling-petals")["path"]).suffix, ".webm")


if __name__ == "__main__":
    unittest.main()
