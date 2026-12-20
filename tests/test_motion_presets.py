"""The training batch's ready motion presets (motion_presets.py; docs/research/training-batch1/README.md): every
graphic.insert_motion_overlay preset makes a valid plan in English and Urdu, draws where it should, builds in the
measured order (pills one by one, checklist ticks in turn, bubbles after the typing dots), never covers a
protected part and draws fast; the photo / phone presets take a picture file, a Media Bin picture or a still of a
video; layout.speaker moves the footage and puts a stage with a hole around it in ONE undo; the renderer's card
options (bold words, rounded and cropped pictures); captions.emphasise's second key-word font (the italic serif)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QColor, QFontDatabase, QImage, QTextCursor
from PySide6.QtWidgets import QApplication

import command_catalog
import command_layer
import craft_checks
import fonts
import media_engine
import motion_assets
import motion_look
import motion_overlay
import motion_presets
import overlay_renderer
from project import Editor, Project

W, H, FPS = 540, 960, 30
URDU = "صبر اور شکر"
QUOTATION = "إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ"
LOOK = motion_look.look(motion_look.DEFAULT_LOOK)
ACCENT = LOOK.palette["accent"]
_SAVED = []


def setUpModule():
    _SAVED.append(fonts.state())


def tearDownModule():
    overlay_renderer.clear_frame_cache()
    motion_presets._MEASURED.clear()
    fonts.restore(_SAVED.pop())  # Qt's font list as this module found it (the leak guard counts it).


def drawn(frame: np.ndarray, x: float, y: float, radius: int = 6) -> bool:
    """Something is drawn within ``radius`` pixels of (x, y)."""
    x, y = int(round(x)), int(round(y))
    patch = frame[max(0, y - radius):y + radius + 1, max(0, x - radius):x + radius + 1, 3]
    return bool((patch > 0).any())


def accent_pixels(frame: np.ndarray) -> int:
    r, g, b = (int(ACCENT[i:i + 2], 16) for i in (1, 3, 5))
    solid = frame[frame[:, :, 3] > 200]
    return int(((abs(solid[:, 0].astype(int) - r) < 30) & (abs(solid[:, 1].astype(int) - g) < 30)
                & (abs(solid[:, 2].astype(int) - b) < 30)).sum())


def write_picture(path: Path, width: int, height: int, colour: str = "#3c78b4") -> Path:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(colour))
    image.save(str(path))
    return path


class PresetCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        motion_overlay.attach(Editor)
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-motion-presets-"))
        cls.picture = write_picture(cls.folder / "photo.png", 320, 200)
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
        self.editor = Editor(Project.new("Presets"))
        self.editor.set_sequence_settings(width=W, height=H, fps=FPS)
        self.editor.motion_asset_library = motion_assets.fixture_library(self.work / "data")
        self.talk = self.editor.add_source(self.probed)
        self.clip = self.editor.add_clip(self.talk, "v1", start_ms=0, in_ms=0, duration_ms=4000)

    def tearDown(self):
        overlay_renderer.clear_frame_cache()

    def place(self, preset, start_ms=0, duration_ms=3000, **options) -> dict:
        placed = self.editor.insert_motion_overlay(preset, start_ms=start_ms, duration_ms=duration_ms, **options)
        return self.editor.project.source(placed["source_id"]).graphic.overlay


# Each preset: its own arguments in English and in Urdu, a time when it is all on screen, and where it draws.
CASES = {
    "pill_label": ({"items": ["Patience", "Gratitude", "Prayer"]}, {"items": ["صبر", "شکر", "نماز"]}, 2500,
                   (0.2, 0.3)),
    "info_card": ({"title": "Three habits", "items": ["Wake for Fajr", "Read one page"]},
                  {"title": "آج کے کام", "items": ["فجر کی نماز", "والدین سے بات"]}, 2500, (0.5, 0.62)),
    "photo_card": ({"text": "Family"}, {"text": "سکون"}, 1500, (0.5, 0.42)),
    "message_bubble": ({"text": "How do I stay patient?", "title": "Ahmed"}, {"text": URDU}, 1500, (0.4, 0.62)),
    "grid_stage": ({"text": "Small deeds", "title": "Lesson one"}, {"text": "چھوٹے اعمال"}, 1500, (0.5, 0.45)),
    "device_frame": ({"text": "Watch the talk"}, {"text": "پورا بیان"}, 1500, (0.5, 0.46)),
    "drawn_underline": ({"text": "light"}, {"text": "نور"}, 1200, (0.5, 0.66)),
}


class EveryPresetTests(PresetCase):
    def test_each_preset_makes_a_valid_plan_in_english_and_urdu_and_draws_where_it_should(self):
        for preset, (english, urdu, at, (sx, sy)) in CASES.items():
            for language, options in (("en", english), ("ur", urdu)):
                with self.subTest(preset=preset, language=language):
                    if preset in motion_presets.NEEDS_IMAGE:
                        options = {**options, "image": str(self.picture)}
                    plan = self.place(preset, **options)
                    overlay_renderer.validate_plan(plan)
                    frame = overlay_renderer.render_frame(plan, at)
                    side = (1 - sx) if (preset == "pill_label" and language == "ur") else sx  # Urdu: the right
                    self.assertTrue(drawn(frame, side * W, sy * H, 40), "Drawn at the preset's own place")
                    if preset != "grid_stage":  # A stage fills the frame; the others leave the corners free.
                        self.assertFalse(drawn(frame, 2, H - 3, 1), "The footage shows around it")
                    texts = [layer for layer in plan["layers"] if layer["kind"] == "text"]
                    if language == "ur" and preset != "drawn_underline":
                        self.assertTrue(texts and all("stroke" in layer for layer in texts
                                                      if motion_look.is_urdu_or_arabic(layer["text"])))
                        self.assertTrue(any(layer["text"] in (options.get("text"), options.get("title"),
                                                              *options.get("items", ())) for layer in texts),
                                        "Urdu words are kept as written (no capitals, no change)")
            self.editor.undo()  # The last one placed, in one undo.

    def test_a_place_and_a_size_move_and_scale_every_preset(self):
        for preset in CASES:
            with self.subTest(preset=preset):
                options = dict(CASES[preset][0])
                if preset in motion_presets.NEEDS_IMAGE:
                    picture = {"path": str(self.picture), "width": 320, "height": 200}
                else:
                    picture = None
                options.pop("image", None)
                at = CASES[preset][2]
                base, moved, sized = (overlay_renderer.render_frame(motion_overlay.build_plan(
                    preset, W, H, FPS, 3000, picture=picture, **extra, **options), at) for extra in (
                    {}, {"x": 0.3, "y": 0.7}, {"size": 0.2}))
                if preset != "grid_stage":
                    ys, xs = np.nonzero(moved[:, :, 3])
                    self.assertAlmostEqual((ys.min() + ys.max()) / 2 / H, 0.7, delta=0.12)
                    self.assertAlmostEqual((xs.min() + xs.max()) / 2 / W, 0.3, delta=0.12)
                if preset == "grid_stage":  # A stage always fills the frame; its headline's size changes.
                    self.assertFalse(np.array_equal(base, sized))
                else:
                    self.assertNotEqual(int((base[:, :, 3] > 0).sum()), int((sized[:, :, 3] > 0).sum()),
                                        "size changes how much is drawn")

    def test_never_over_a_protected_part(self):
        self.editor.set_source_protected_ranges(self.talk, [[1000, 2000]])
        before = self.editor.project.to_dict()
        for preset in CASES:
            options = dict(CASES[preset][0])
            if preset in motion_presets.NEEDS_IMAGE:
                options["image"] = str(self.picture)
            with self.subTest(preset=preset), self.assertRaisesRegex(ValueError, "protected part"):
                self.editor.insert_motion_overlay(preset, start_ms=500, duration_ms=1000, **options)
        self.assertEqual(self.editor.project.to_dict(), before)
        self.place("pill_label", start_ms=2000, duration_ms=1500, text="After the verse")

    def test_wrong_requests_say_why(self):
        for args, words in (({"preset": "pill_label"}, "needs its words"),
                            ({"preset": "pill_label", "items": ["a", "b", "c", "d", "e"]}, "at most 4"),
                            ({"preset": "pill_label", "text": QUOTATION}, "Arabic quotation"),
                            ({"preset": "info_card", "title": "Duas", "items": [QUOTATION]}, "Arabic quotation"),
                            ({"preset": "message_bubble"}, "needs the words"),
                            ({"preset": "message_bubble", "text": "Hi", "mode": "shout"}, "mode is one of"),
                            ({"preset": "photo_card"}, "needs a picture"),
                            ({"preset": "photo_card", "image": str(self.work / "none.png")}, "PNG or JPEG"),
                            ({"preset": "grid_stage", "text": "Hi", "image": str(self.picture)}, "takes no image"),
                            ({"preset": "text_pop", "text": "Hi", "mode": "dots"}, "takes no items"),
                            ({"preset": "grid_stage", "text": "Hi", "asset_id": "cutroom:test-star"},
                             "takes no asset_id")):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, words):
                self.editor.insert_motion_overlay(**args)

    def test_presets_draw_fast_at_1080_by_1920(self):
        speeds = {}
        picture = {"path": str(self.picture), "width": 320, "height": 200}
        for preset, (english, _urdu, _at, _place) in CASES.items():
            plan = motion_overlay.build_plan(preset, 1080, 1920, FPS, 1000, picture=picture, **english)
            drawer = overlay_renderer.OverlayDrawer(overlay_renderer.compile_plan(plan), threads=1)
            out = np.empty((1920, 1080, 4), np.uint8)
            began = time.perf_counter()
            count = overlay_renderer.frame_count(drawer.plan)
            for index in range(count):
                drawer.draw(index, out)
            speeds[preset] = count / (time.perf_counter() - began)
            drawer.close()
        slow = {preset: round(fps, 1) for preset, fps in speeds.items() if fps < 4}
        self.assertFalse(slow, f"One drawing process draws at least 4 frames a second (measured {speeds})")


class FontStateTests(PresetCase):
    def test_placing_presets_leaves_qt_fonts_as_they_were(self):
        # Shaping registers Cutroom's fonts and the Segoe UI stand-in for the whole process; a command that only
        # measures words must not (test_graphic_styles drew its stock-font text differently after one did).
        fonts.restore(_SAVED[0])  # Qt's fonts as this module found them; the renders above registered more.
        motion_presets._MEASURED.clear()
        before = fonts.state()
        self.editor.insert_motion_overlay("pill_label", start_ms=0, duration_ms=2000, items=["Fresh", "Words"])
        self.editor.insert_motion_overlay("info_card", start_ms=0, duration_ms=2000, title="آج",
                                          items=["فجر کی نماز"])
        self.editor.speaker_layout(self.clip, "speaker_circle", start_ms=0, duration_ms=2000, text="Patience")
        self.assertEqual(fonts.state(), before)


class BuildOrderTests(PresetCase):
    def test_stacked_pills_build_in_one_by_one_left_aligned(self):
        plan = self.place("pill_label", items=["One", "Two", "Three"])
        pills = [layer for layer in plan["layers"] if layer["id"].endswith("-pill")]
        starts = [layer["start_ms"] for layer in pills]
        self.assertEqual(starts, sorted(starts))
        self.assertTrue(all(400 <= b - a <= 900 for a, b in zip(starts, starts[1:])), starts)
        early = overlay_renderer.render_frame(plan, starts[1] - 50)
        late = overlay_renderer.render_frame(plan, starts[2] + 400)
        second_y = pills[1]["transform"]["y"]
        self.assertFalse(drawn(early, W * 0.15, second_y, 2), "The second pill is not there yet")
        self.assertTrue(drawn(late, W * 0.15, second_y, 2))
        lefts = [layer["transform"]["x"][-1]["v"] - layer["width"] / 2 for layer in pills]
        self.assertAlmostEqual(max(lefts) - min(lefts), 0, delta=0.5, msg="Left aligned")
        urdu = self.place("pill_label", start_ms=0, items=["صبر", "شکر"])
        urdu_pills = [layer for layer in urdu["layers"] if layer["id"].endswith("-pill")]
        rights = [layer["transform"]["x"][-1]["v"] + layer["width"] / 2 for layer in urdu_pills]
        self.assertAlmostEqual(max(rights) - min(rights), 0, delta=0.5, msg="Urdu pills are right aligned")
        self.assertGreater(min(rights), W / 2)

    def test_checklist_ticks_come_in_turn_and_the_card_rises_in(self):
        plan = self.place("info_card", duration_ms=4000, title="Today", items=["Fajr", "Quran", "Parents"],
                          mode="checklist")
        ticks = [layer for layer in plan["layers"] if layer["id"].endswith("-tick")]
        self.assertEqual(len(ticks), 3)
        starts = [layer["start_ms"] for layer in ticks]
        self.assertTrue(all(600 <= b - a <= 1200 for a, b in zip(starts, starts[1:])), starts)
        counts = [accent_pixels(overlay_renderer.render_frame(plan, start + 400)) for start in starts]
        self.assertTrue(counts[0] < counts[1] < counts[2], f"Each tick box fills in turn: {counts}")
        card = next(layer for layer in plan["layers"] if layer["id"] == "card")
        self.assertLessEqual(card["transform"]["y"][1]["t"], 400, "In within 200-400 ms")
        last = card["transform"]["opacity"]
        self.assertTrue(150 <= last[-1]["t"] - last[-2]["t"] <= 300, "Out within 150-300 ms")

    def test_a_bubble_types_in_after_three_dots_and_the_comment_box_has_a_send_arrow(self):
        plan = self.place("message_bubble", text="Is it too late to start?", duration_ms=2500)
        ids = [layer["id"] for layer in plan["layers"]]
        self.assertIn("typing-dot3", ids)
        words = next(layer for layer in plan["layers"] if layer["id"] == "words")
        self.assertEqual(words["start_ms"], motion_presets.TYPING_MS)
        dots = overlay_renderer.render_frame(plan, 200)
        full = overlay_renderer.render_frame(plan, 1500)
        self.assertGreater(int((full[:, :, 3] > 0).sum()), 4 * int((dots[:, :, 3] > 0).sum()))
        answer = self.place("message_bubble", text="Never", mode="answer", duration_ms=2500)
        tail = next(layer for layer in answer["layers"] if layer["id"] == "tail")
        self.assertGreater(tail["transform"]["x"], W / 2, "An answer comes from the right")
        box = self.place("message_bubble", text="SABR", mode="comment_box", duration_ms=2500)
        ids = [layer["id"] for layer in box["layers"]]
        self.assertIn("send-arrow", ids)
        keyword = next(layer for layer in box["layers"] if layer["id"] == "keyword")
        self.assertIn("SABR", keyword["text"])
        urdu = motion_overlay.build_plan("message_bubble", W, H, FPS, 2500, text="صبر", mode="comment_box")
        label = next(layer for layer in urdu["layers"] if layer["id"] == "label")
        self.assertTrue(motion_look.is_urdu_or_arabic(label["text"]), "An Urdu keyword gets an Urdu label")

    def test_the_grid_stage_fills_the_frame_and_its_lines_draw_on(self):
        plan = self.place("grid_stage", text="Chapter two", mode="grid")
        frame = overlay_renderer.render_frame(plan, 1500)
        self.assertTrue((frame[:, :, 3] == 255).all(), "A stage replaces the picture")
        grid = next(layer for layer in plan["layers"] if layer["id"] == "grid")
        self.assertEqual([key["v"] for key in grid["transform"]["draw"]], [0.0, 1.0])
        self.assertLessEqual(grid["transform"]["draw"][-1]["t"], 400)
        dots = self.place("grid_stage", text="Chapter two", mode="dots", start_ms=0)
        self.assertIn("dots", [layer["id"] for layer in dots["layers"]])

    def test_the_progress_bar_s_words_are_readable_even_with_a_long_label(self):
        # Proof run 7 (4 Dec 2026): "posting consistently" on the bar drew its "0%" 16 px high (a 24 px font) and the
        # label 20 px; the check refused the piece. Every word is at least MIN_TEXT_PX at 1080; a long label goes
        # above the bar instead of shrinking.
        for label in ("posting consistently", "Goal"):
            with self.subTest(label):
                plan = motion_overlay.build_plan("progress_line", 1080, 1920, 30, 2200, text=label, look="mono_gold")
                sizes = [layer["font_size"] for layer in plan["layers"] if layer.get("kind") == "text"]
                self.assertTrue(sizes)
                self.assertGreaterEqual(min(sizes), 28, sizes)
                self.assertGreaterEqual(motion_presets.MIN_TEXT_PX, 28)

    def test_an_urdu_underline_draws_from_the_right(self):
        english = motion_overlay.build_plan("drawn_underline", W, H, FPS, 1000, text="light")["layers"][0]
        urdu = motion_overlay.build_plan("drawn_underline", W, H, FPS, 1000, text="نور")["layers"][0]
        self.assertLess(english["path"][0][1], english["path"][-1][-2])
        self.assertGreater(urdu["path"][0][1], urdu["path"][-1][-2])
        half = overlay_renderer.render_frame(motion_overlay.build_plan("drawn_underline", W, H, FPS, 1000,
                                                                       text="نور"), 150)
        xs = np.nonzero(half[:, :, 3].any(axis=0))[0]
        self.assertGreater(xs.min(), W / 2 - 5, "Half drawn: only the right half")


class PictureTests(PresetCase):
    def test_a_media_bin_picture_and_a_still_of_a_video(self):
        photo = self.editor.add_source(media_engine.probe_media(self.picture))
        plan = self.place("photo_card", image=photo)
        sprite = next(layer for layer in plan["layers"] if layer["kind"] == "sprite")
        self.assertEqual(Path(sprite["file"]), self.picture.resolve())
        self.assertTrue(sprite["cover"] and sprite["radius"] > 0)
        phone = self.place("device_frame", image=self.talk, image_ms=1000, start_ms=0)
        screen = next(layer for layer in phone["layers"] if layer["kind"] == "sprite")
        still = Path(screen["file"])
        self.assertTrue(still.is_file())
        self.assertIn("stills", still.parts, "The still is kept in the motion asset folder")
        frame = overlay_renderer.render_frame(phone, 1500)
        middle = frame[H // 2 - 5:H // 2 + 5, W // 2 - 5:W // 2 + 5]
        self.assertTrue((middle[:, :, 3] == 255).all())
        self.assertTrue((abs(middle[:, :, 1].astype(int) - 0x80) < 20).all(), "The video's green still")
        again = self.place("device_frame", image=self.talk, image_ms=1000, start_ms=0)
        self.assertEqual(next(layer for layer in again["layers"] if layer["kind"] == "sprite")["file"], str(still))

    def test_the_content_policy_sees_the_picture(self):
        seen = []

        def gate(source):
            seen.append(source.path)
            raise ValueError("This file is blocked by the content policy.")
        self.editor.content_gate = gate
        with self.assertRaisesRegex(ValueError, "content policy"):
            self.editor.insert_motion_overlay("photo_card", start_ms=0, duration_ms=1500, image=str(self.picture))
        self.assertEqual([Path(path).name for path in seen], ["photo.png"])

    def test_rounded_corners_and_cover_are_drawn_by_the_renderer(self):
        striped = QImage(200, 50, QImage.Format.Format_RGB32)
        striped.fill(QColor("#0000ff"))
        for x in range(75, 125):
            for y in range(50):
                striped.setPixelColor(x, y, QColor("#00ff00"))
        path = self.work / "striped.png"
        striped.save(str(path))
        plan = {"width": 120, "height": 120, "fps": 10, "duration_ms": 100, "layers": [
            {"id": "card", "kind": "sprite", "file": str(path), "size": [100, 100], "cover": True, "radius": 30,
             "anchor": [0, 0], "duration_ms": 100, "transform": {"x": 10, "y": 10}}]}
        frame = overlay_renderer.render_frame(plan, 0)
        self.assertEqual(int(frame[11, 11, 3]), 0, "The corner is rounded off")
        self.assertEqual(int(frame[60, 60, 3]), 255)
        solid = frame[frame[:, :, 3] == 255]
        self.assertTrue((solid[:, 1] > 200).all() and (solid[:, 2] < 60).all(), "Only the middle (green) is shown")
        with self.assertRaisesRegex(overlay_renderer.OverlayPlanError, "cover needs the size"):
            overlay_renderer.validate_plan({**plan, "layers": [{**plan["layers"][0], "size": None}]})

    def test_bold_words_are_wider(self):
        layers = [{"id": name, "kind": "text", "text": "Patience and prayer", "font": fonts.ENGLISH_FONT,
                   "font_size": 40, "duration_ms": 100, **extra} for name, extra in (("plain", {}),
                                                                                     ("bold", {"bold": True}))]
        plain, bold = overlay_renderer.compile_plan({"width": 64, "height": 64, "fps": 10, "duration_ms": 100,
                                                     "layers": layers})["layers"]
        self.assertGreater(bold["box"][2], plain["box"][2] * 1.03)
        with self.assertRaisesRegex(overlay_renderer.OverlayPlanError, "bold"):
            overlay_renderer.validate_plan({"width": 64, "height": 64, "duration_ms": 100,
                                            "layers": [{**layers[0], "bold": "yes"}]})

    def test_craft_checks_measure_what_a_preset_draws(self):
        placed = self.editor.insert_motion_overlay("pill_label", start_ms=0, duration_ms=2000, items=["One", "Two"])
        clip = self.editor.project.clip(placed["clip_id"])
        frames = craft_checks.drawn_boxes(self.editor.project, clip)
        boxes = [box for _at, found in frames for box in found]
        self.assertTrue(boxes)
        widest = max(box[2] for box in boxes)
        self.assertLess(widest, 0.6 * W, "Pills, not the whole frame")
        self.assertLess(max(box[0] + box[2] for box in boxes), 0.7 * W, "On the left side")


class SpeakerLayoutTests(PresetCase):
    def test_speaker_circle_moves_the_footage_and_cuts_a_hole_in_one_undo(self):
        before = self.editor.project.to_dict()
        result = command_layer.run(self.editor, "layout.speaker", {
            "clip_id": self.clip, "layout": "speaker_circle", "start_ms": 500, "duration_ms": 3000,
            "text": "Patience is light", "items": ["Sabr", "Shukr"], "face_x": 0.5, "face_y": 0.35})
        project = self.editor.project
        clip = project.clip(self.clip)
        effect = clip.effects[-1]
        self.assertEqual(effect.kind, "transform")
        scale = effect.keyframes["scale"]
        self.assertEqual([key.time_ms for key in scale], [500, 900, 3100, 3500])
        self.assertEqual([key.value for key in scale][::3], [1.0, 1.0])
        self.assertLess(scale[1].value, 0.9)
        stage_track = project.track(result["track_id"])
        order = [track.id for track in project.tracks]
        self.assertEqual(order.index(stage_track.id), order.index(clip.track_id) + 1, "Right above the speaker")
        plan = project.source(result["source_id"]).graphic.overlay
        frame = overlay_renderer.render_frame(plan, 1500)
        self.assertEqual(int(frame[int(0.27 * H), W // 2, 3]), 0, "The face shows through the circle")
        self.assertEqual(int(frame[int(0.9 * H), 3, 3]), 255, "The stage around it")
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_the_other_layouts_and_the_moved_footage_covers_the_window(self):
        for layout in ("speaker_bottom", "speaker_side"):
            with self.subTest(layout=layout):
                plan, move = motion_presets.layout_plan(layout, W, H, FPS, 3000, LOOK, text="صبر کا پھل",
                                                        face_y=0.35)
                overlay_renderer.validate_plan(plan)
                frame = overlay_renderer.render_frame(plan, 1500)
                if layout == "speaker_bottom":
                    self.assertGreater(move["y"], 0.3 * H)
                    self.assertEqual(int(frame[5, W // 2, 3]), 255, "A panel on top")
                    self.assertEqual(int(frame[H - 5, W // 2, 3]), 0, "The speaker below")
                else:
                    holes = np.argwhere(frame[:, :, 3] == 0)
                    top, left = holes.min(axis=0)
                    bottom, right = holes.max(axis=0)
                    s, dx, dy = move["scale"], move["x"], move["y"]
                    self.assertLessEqual(W / 2 + dx - s * W / 2, left + 1)
                    self.assertGreaterEqual(W / 2 + dx + s * W / 2, right - 1)
                    self.assertLessEqual(H / 2 + dy - s * H / 2, top + 1)
                    self.assertGreaterEqual(H / 2 + dy + s * H / 2, bottom - 1)

    def test_layouts_never_touch_a_protected_part_and_stay_inside_the_clip(self):
        self.editor.set_source_protected_ranges(self.talk, [[1000, 2000]])
        before = self.editor.project.to_dict()
        with self.assertRaisesRegex(ValueError, "protected part"):
            self.editor.speaker_layout(self.clip, "speaker_side", start_ms=0, duration_ms=1500, text="Hi")
        with self.assertRaisesRegex(ValueError, "inside the clip"):
            self.editor.speaker_layout(self.clip, "speaker_side", start_ms=2500, duration_ms=3000, text="Hi")
        with self.assertRaisesRegex(ValueError, "Arabic quotation"):
            self.editor.speaker_layout(self.clip, "speaker_side", start_ms=2000, duration_ms=1500, text=QUOTATION)
        self.assertEqual(self.editor.project.to_dict(), before)


class SerifKeyWordTests(unittest.TestCase):
    def setUp(self):
        from command_fixtures import basic
        import motion_templates
        self.editor, _refs = basic()
        payload = motion_templates.default_caption(self.editor.project)
        self.editor.insert_caption_template(payload, [[20000, 21500, "Zakat purifies wealth"],
                                                      [22000, 24000, "اللہ نے ہمیں صبر کا حکم دیا"]])

    def captions(self):
        tracks = {t.id for t in self.editor.project.tracks if t.name.casefold().startswith("caption")}
        return [self.editor.project.source(c.source_id).graphic
                for c in sorted(self.editor.project.clips, key=lambda c: c.start_ms) if c.track_id in tracks]

    def test_the_key_word_in_the_italic_serif_and_bigger_urdu_keeps_its_nastaliq(self):
        from graphics_renderer import text_document
        self.assertEqual(command_layer.run(self.editor, "captions.emphasise", {"font": "serif", "size": 1.6}), 2)
        english, urdu = self.captions()
        self.assertEqual((english.emphasis_font, english.emphasis_scale), (fonts.SERIF_ACCENT_FONT, 1.6))
        for graphic, word, serif in ((english, "Zakat", True), (urdu, "صبر", False)):
            document, _top = text_document(graphic)
            cursor = document.find(word)
            self.assertFalse(cursor.isNull(), word)
            middle = QTextCursor(document)
            middle.setPosition(cursor.selectionStart() + 1)
            style = middle.charFormat()
            self.assertEqual(fonts.SERIF_ACCENT_FONT in (style.fontFamilies() or []), serif, word)
            self.assertEqual(style.fontItalic(), serif, word)
            self.assertEqual(style.font().pixelSize(), round(graphic.font_size * 1.6), word)
        self.assertTrue(QFontDatabase.hasFamily(fonts.SERIF_ACCENT_FONT), "Drawn in the shipped font itself")
        self.editor.undo()
        self.assertEqual({g.emphasis_font for g in self.captions()}, {""})

    def test_wrong_font_or_size_say_why_and_a_changed_font_is_a_change(self):
        self.editor.emphasise_captions()
        with self.assertRaisesRegex(ValueError, "already have"):
            self.editor.emphasise_captions()
        self.assertEqual(self.editor.emphasise_captions(font="serif"), 2)
        with self.assertRaisesRegex(ValueError, "font is"):
            self.editor.emphasise_captions(font="Comic")
        with self.assertRaisesRegex(ValueError, "size"):
            self.editor.emphasise_captions(size=4)
        from effects import Graphic, validate_graphic
        with self.assertRaises(ValueError):
            validate_graphic(Graphic(kind="text", text="a b", emphasis_scale=5.0))


if __name__ == "__main__":
    unittest.main()
