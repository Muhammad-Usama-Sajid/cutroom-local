"""Request 114: the footage layouts of the training batch (footage_layouts.py) - layout.cutout_sticker,
layout.new_background, layout.make_room, layout.split, layout.focus_box and layout.band.

Each is ONE undo, puts its layers in the right order, draws what it should in a paused frame (the real renderer, a
real video and a person mask written for the test), keeps soft edges and depth (a stroke and a shadow round the
sticker, a soft shadow under the cut-out, a rounded card), refuses a protected part (recitation) and an Arabic
quotation in its words, and is a registered command with a knowledge card."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import cv2
import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import command_catalog
import command_layer
import footage_layouts
import media_engine as engine
import motion_assets
import overlay_renderer
from project import Editor, Project
import subject_isolation

_SAVED = []


def setUpModule():
    import fonts
    _SAVED.append(fonts.state())


def tearDownModule():
    # Qt's font list as this module found it: the layouts register Amiri, Anton, Gulzar... (the leak guard counts
    # them; 17 Nov 2026 it found them left behind after the panel's tests).
    import fonts
    fonts.restore(_SAVED.pop())


W, H, FPS = 320, 180, 30
SPEAKER = (40, 128, 42)        # The speaker video: plain green (RGB).
PHOTO = (180, 60, 40)          # The other picture: plain red-brown.
QUOTATION = "إِنَّمَا الْأَعْمَالُ بِالنِّيَّاتِ"
RECORD = {"key": "1a" * 12, "in_ms": 0, "duration_ms": 4000, "rate": "30", "width": 160, "height": 90}


def _ffmpeg():
    try:
        return engine.discover_tools()[0]
    except engine.MediaError:
        return None


FFMPEG = _ffmpeg()


@unittest.skipUnless(FFMPEG and shutil.which(FFMPEG), "FFmpeg needed")
class LayoutCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        command_catalog.install_commands()
        cls.folder = Path(tempfile.mkdtemp(prefix="cutroom-layouts-"))
        cls.video = cls.folder / "talk.mp4"
        colour = "0x{:02x}{:02x}{:02x}".format(*SPEAKER)
        subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s={W}x{H}:r={FPS}:d=4",
                        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "4", "-c:v", "libx264", "-qp", "0",
                        "-pix_fmt", "yuv444p", "-c:a", "aac", str(cls.video)], check=True, capture_output=True,
                       timeout=60, **engine._process_options())
        cls.photo = cls.folder / "photo.png"
        cv2.imwrite(str(cls.photo), np.full((360, 480, 3), PHOTO[::-1], np.uint8))
        # The person mask: an upright ellipse in the middle (the speaker), on every frame.
        masks = cls.folder / "masks" / f"mask-{RECORD['key']}"
        masks.mkdir(parents=True)
        frame = np.zeros((90, 160), np.uint8)
        cv2.ellipse(frame, (80, 50), (22, 36), 0, 0, 360, 255, -1)
        frame = cv2.GaussianBlur(frame, (0, 0), 1.0)
        for index in range(120):
            cv2.imwrite(str(masks / f"f{index:06d}.png"), frame)
        (masks / ".complete").write_text("120\n", encoding="ascii")
        cls.probed = engine.probe_media(cls.video)

    @classmethod
    def tearDownClass(cls):
        overlay_renderer.clear_frame_cache()
        shutil.rmtree(cls.folder, ignore_errors=True)

    def setUp(self):
        patcher = mock.patch.object(subject_isolation, "MASK_DIR", self.folder / "masks")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.work = Path(tempfile.mkdtemp(prefix="case-", dir=self.folder))
        self.editor = self.make(W, H)

    def make(self, width, height):
        editor = Editor(Project.new("Layouts"))
        editor.set_sequence_settings(width=width, height=height, fps=FPS)
        editor.motion_asset_library = motion_assets.fixture_library(self.work / "data")
        self.talk = editor.add_source(self.probed)
        self.clip = editor.add_clip(self.talk, "v1", start_ms=0, in_ms=0, duration_ms=4000)
        self.picture = editor.add_source(engine.probe_media(self.photo))
        return editor

    def paused(self, at_ms, editor=None):
        editor = editor or self.editor
        path = engine.render_frame(editor.project, at_ms, self.work / f"frame-{os.urandom(4).hex()}.png")
        image = QImage(str(path)).convertToFormat(QImage.Format.Format_RGB888)
        width, height = image.width(), image.height()
        data = np.frombuffer(image.constBits(), np.uint8, image.bytesPerLine() * height)
        return data.reshape(height, image.bytesPerLine())[:, :width * 3].reshape(height, width, 3).astype(int)

    def near(self, pixel, colour, tolerance=14):
        return all(abs(int(a) - int(b)) <= tolerance for a, b in zip(pixel, colour))

    def order(self, *track_ids):
        ids = [track.id for track in self.editor.project.tracks]
        return [ids.index(track_id) for track_id in track_ids]


class StickerTests(LayoutCase):
    def test_a_sticker_has_a_white_stroke_and_a_soft_shadow_round_the_person(self):
        picture = np.full((200, 160, 3), (60, 90, 120), np.uint8)
        alpha = np.zeros((200, 160), np.uint8)
        cv2.ellipse(alpha, (80, 110), (40, 70), 0, 0, 360, 255, -1)
        made = footage_layouts.sticker_png(picture, alpha, self.work / "stickers", stroke=0.05)
        rgba = cv2.imread(made["path"], cv2.IMREAD_UNCHANGED)
        self.assertEqual(rgba.shape[2], 4)
        ring = rgba[(rgba[:, :, 3] > 240) & (rgba[:, :, :3].min(axis=2) > 235)]
        self.assertGreater(len(ring), 200, "A white stroke round the person")
        left, top = made["box"][:2]
        inside = rgba[110 - top, 80 - left]
        self.assertTrue(self.near(inside[:3], (60, 90, 120), 3), "The person keeps its own colours")
        bottom = np.where(rgba[:, :, 3] > 2)[0].max()
        stroke_bottom = np.where((rgba[:, :, :3].min(axis=2) > 235) & (rgba[:, :, 3] > 240))[0].max()
        self.assertGreater(bottom, stroke_bottom + 2, "A soft shadow below the stroke")
        soft = rgba[bottom - 1, :, 3]
        self.assertLess(int(soft.max()), 200, "The shadow is soft, not a hard edge")
        again = footage_layouts.sticker_png(picture, alpha, self.work / "stickers", stroke=0.05)
        self.assertEqual(again["path"], made["path"], "Made once (named by its content)")
        with self.assertRaisesRegex(ValueError, "No person"):
            footage_layouts.sticker_png(picture, np.zeros_like(alpha), self.work / "stickers")

    def test_the_sticker_pops_in_tilted_from_the_clips_mask_in_one_undo(self):
        self.editor.project.clip(self.clip).subject_mask = dict(RECORD)
        before = self.editor.project.to_dict()
        result = command_layer.run(self.editor, "layout.cutout_sticker", {
            "clip_id": self.clip, "start_ms": 1000, "duration_ms": 1800, "x": 0.3, "size": 0.7, "name": "Ahmed",
            "name_title": "Teacher"})
        project = self.editor.project
        self.assertEqual(self.order(project.clip(self.clip).track_id, result["track_id"]), [0, 1])
        plan = project.source(result["source_id"]).graphic.overlay
        sticker = next(layer for layer in plan["layers"] if layer["id"] == "sticker")
        self.assertEqual(sticker["kind"], "sprite")
        scale = sticker["transform"]["scale"]
        self.assertLess(scale[0]["v"], 0.7, "It pops in")
        self.assertNotEqual(sticker["transform"]["rotation"][1]["v"], 0, "Tilted")
        self.assertTrue(any(layer["id"].startswith("tag-") for layer in plan["layers"]), "A name tag")
        frame = overlay_renderer.render_frame(plan, 900)
        self.assertGreater(int(frame[:, :, 3].max()), 200)
        self.assertEqual(int(frame[5, W - 5, 3]), 0, "Over the footage: the rest stays clear")
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_without_a_mask_or_a_picture_it_says_so(self):
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.work), "CUTROOM_SEGMENT_MODEL": ""}):
            with self.assertRaisesRegex(ValueError, "could not be cut out"):
                self.editor.cutout_sticker(self.clip, 1000, 1500)


class BackgroundTests(LayoutCase):
    def test_a_picture_behind_the_speakers_cutout(self):
        before = self.editor.project.to_dict()
        result = self.editor.new_background(self.clip, 1000, 2000, background=self.picture, record=dict(RECORD))
        project = self.editor.project
        cutout = project.clip(result["cutout_clip_id"])
        ground = project.clip(result["background_clip_ids"][0])
        self.assertEqual(self.order(project.clip(self.clip).track_id, ground.track_id, cutout.track_id), [0, 1, 2])
        self.assertEqual(cutout.effects[0].kind, "subject")
        self.assertEqual(cutout.effects[0].params["background"], "remove")
        self.assertIn("drop_shadow", [effect.kind for effect in cutout.effects], "Depth: a soft shadow")
        self.assertFalse(cutout.sound)
        frame = self.paused(2000)
        self.assertTrue(self.near(frame[H // 2 + 10, W // 2], SPEAKER), frame[H // 2 + 10, W // 2])
        self.assertTrue(self.near(frame[10, 10], PHOTO), frame[10, 10])
        self.assertTrue(self.near(frame[10, 10], PHOTO) and self.near(frame[H - 5, W - 5], PHOTO), "Covers it all")
        self.assertTrue(self.near(self.paused(500)[10, 10], SPEAKER), "Only for its time")
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_a_stage_or_turns_and_no_mask_says_so(self):
        with self.assertRaisesRegex(ValueError, "no person mask"):
            self.editor.new_background(self.clip, 1000, 2000, stage="grid")
        result = self.editor.new_background(self.clip, 1000, 2000, stage="grid", record=dict(RECORD))
        frame = self.paused(2000)
        self.assertFalse(self.near(frame[10, 10], SPEAKER), "A stage behind")
        self.assertTrue(self.near(frame[H // 2 + 10, W // 2], SPEAKER))
        self.assertEqual(len(result["background_clip_ids"]), 1)
        other = self.editor.add_source(engine.probe_media(self.photo))
        turns = self.editor.new_background(self.clip, 3000, 900, backgrounds=[self.picture, other],
                                           record=dict(RECORD))
        clips = [self.editor.project.clip(item) for item in turns["background_clip_ids"]]
        self.assertEqual([(clip.start_ms, clip.duration_ms) for clip in clips], [(3000, 450), (3450, 450)])


class MakeRoomTests(LayoutCase):
    def test_the_speaker_glides_down_a_panel_comes_in_and_the_head_stays_in_front(self):
        before = self.editor.project.to_dict()
        result = self.editor.make_room(self.clip, 1000, 2400, side="down", amount=0.3, record=dict(RECORD))
        project = self.editor.project
        effect = project.clip(self.clip).effects[-1]
        keys = effect.keyframes["y"]
        self.assertEqual([key.time_ms for key in keys], [1000, 1400, 3000, 3400])
        self.assertEqual([key.value for key in keys], [0.0, 54.0, 54.0, 0.0])
        self.assertEqual(keys[0].interpolation, "cubic", "It glides (the Move curve)")
        panel = project.clip(result["panel_clip_id"])
        cutout = project.clip(result["cutout_clip_id"])
        self.assertEqual(self.order(project.clip(self.clip).track_id, panel.track_id, cutout.track_id), [0, 1, 2])
        plan = project.source(panel.source_id).graphic.overlay
        frame = overlay_renderer.render_frame(plan, 1200)
        self.assertEqual(int(frame[10, W // 2, 3]), 255, "A panel on top")
        self.assertEqual(int(frame[H - 10, W // 2, 3]), 0, "The speaker below")
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_sideways_without_a_mask_has_no_cutout(self):
        result = self.editor.make_room(self.clip, 1000, 2000, side="left", amount=0.4)
        self.assertEqual(result["cutout_clip_id"], "")
        self.assertEqual(result["move"], {"x": -128.0, "y": 0.0})
        frame = self.paused(2000)
        self.assertFalse(self.near(frame[H // 2, W - 10], SPEAKER), "The panel fills the free right side")
        self.assertTrue(self.near(frame[H // 2, 20], SPEAKER))


class SplitTests(LayoutCase):
    def test_side_by_side_the_speaker_left_the_picture_right_and_a_line(self):
        before = self.editor.project.to_dict()
        result = self.editor.split_layout(self.clip, 1000, 2400, other=self.picture, direction="side_by_side")
        project = self.editor.project
        other = project.clip(result["other_clip_ids"][0])
        self.assertEqual([effect.kind for effect in other.effects], ["crop", "transform"], "Cropped, then moved")
        self.assertTrue(result["line_clip_id"])
        frame = self.paused(2200)
        self.assertTrue(self.near(frame[H // 2, W // 4], SPEAKER), frame[H // 2, W // 4])
        self.assertTrue(self.near(frame[H // 2, 3 * W // 4], PHOTO), frame[H // 2, 3 * W // 4])
        self.assertTrue(self.near(frame[5, W - 5], PHOTO), "The picture covers its whole part")
        self.assertTrue(self.near(self.paused(500)[H // 2, 3 * W // 4], SPEAKER), "Only for its time")
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)

    def test_three_parts_in_a_tall_frame_and_the_head_can_pop_out(self):
        editor = self.make(180, 320)
        result = editor.split_layout(self.clip, 1000, 2400, other=self.picture, other_2=self.picture,
                                     direction="top_bottom", pop_out=True, record=dict(RECORD))
        self.assertEqual(result["parts"], 3)
        self.assertGreater(result["speaker_move"]["scale"], 1.0, "The wide speaker covers its tall part")
        frame = self.paused(2200, editor)
        self.assertTrue(self.near(frame[50, 90], SPEAKER), frame[50, 90])
        self.assertTrue(self.near(frame[160, 10], PHOTO), frame[160, 10])
        self.assertTrue(self.near(frame[300, 10], PHOTO), frame[300, 10])
        self.assertTrue(result["cutout_clip_id"])
        with self.assertRaisesRegex(ValueError, "other is the picture"):
            editor.split_layout(self.clip, 1000, 2000)


class FocusBoxTests(LayoutCase):
    def test_the_shot_glides_into_a_rounded_card_over_a_blurred_darker_copy(self):
        before = self.editor.project.to_dict()
        result = self.editor.focus_box(self.clip, 1000, 2400, size=0.7, y=0.45, text="Removed the pauses")
        project = self.editor.project
        card = project.clip(result["card_clip_id"])
        track = project.track(card.track_id)
        self.assertEqual(track.matte_mode, "alpha", "The card is shaped by a rounded matte")
        tracks = [item.id for item in project.tracks if item.kind == "Video"]
        self.assertEqual(tracks.index(card.track_id) + 1,
                         tracks.index(next(item.id for item in project.tracks if item.name.startswith(
                             "Focus box matte"))), "The matte is right above the card")
        blurred = project.clip(result["blurred_clip_id"])
        self.assertIn("blur", [effect.kind for effect in blurred.effects])
        frame = self.paused(2200)
        middle = frame[int(0.45 * H), W // 2]
        self.assertTrue(self.near(middle, SPEAKER), middle)
        outside = frame[5, 5]
        self.assertLess(sum(outside), sum(SPEAKER) - 30, "The copy around the card is darker")
        card_left = W // 2 - int(0.35 * W)
        card_top = int(0.45 * H) - int(0.35 * H)
        self.assertFalse(self.near(frame[card_top + 1, card_left + 1], SPEAKER), "The card's corner is rounded")
        self.assertTrue(self.near(frame[card_top + 10, card_left + 10], SPEAKER))
        self.editor.undo()
        self.assertEqual(self.editor.project.to_dict(), before)


    def test_in_a_tall_frame_the_card_is_a_tall_card_the_picture_fills(self):
        editor = self.make(180, 320)
        editor.focus_box(self.clip, 1000, 2400, size=0.8, y=0.4)
        frame = self.paused(2200, editor)
        card_w = 0.8 * 180
        card_h = min(0.8 * 320, 1.1 * card_w)
        top, bottom = int(0.4 * 320 - card_h / 2), int(0.4 * 320 + card_h / 2)
        for y in (top + 6, int(0.4 * 320), bottom - 6):
            self.assertTrue(self.near(frame[y, 90], SPEAKER), f"No black bar inside the card at {y}")
        self.assertFalse(self.near(frame[bottom + 8, 90], SPEAKER), "Below the card: the blurred, darker copy")


class BandTests(LayoutCase):
    def test_a_wide_talk_as_a_band_in_a_tall_frame_with_its_blurred_copy_around(self):
        editor = self.make(180, 320)
        result = editor.band_layout(self.clip, title="Patience", text="The key")
        x, y, w, h = result["band"]
        self.assertEqual((x, w), (0.0, 180.0))
        self.assertAlmostEqual(h, 101.2, 1)
        frame = self.paused(2000, editor)
        self.assertTrue(self.near(frame[160, 90], SPEAKER), frame[160, 90])
        top = frame[60, 10]
        self.assertTrue(sum(top) < sum(SPEAKER) - 20 and top[1] > top[0], "A darker copy of the green above")
        self.assertEqual(result["blurred_clip_id"] != "", True)

    def test_a_stage_band_and_a_too_tall_picture(self):
        editor = self.make(180, 320)
        editor.band_layout(self.clip, background="stage", band_y=0.45, title="Patience")
        frame = self.paused(2000, editor)
        self.assertFalse(self.near(frame[20, 90], SPEAKER), "The stage around the band")
        self.assertTrue(self.near(frame[int(0.45 * 320), 90], SPEAKER))
        wide = self.make(W, H)
        with self.assertRaisesRegex(ValueError, "too tall"):
            wide.band_layout(self.clip)  # A wide frame: the wide picture already fills it.


class RulesTests(LayoutCase):
    def test_every_layout_refuses_a_protected_part_and_a_quotation(self):
        tall = self.make(180, 320)
        tall.set_source_protected_ranges(self.talk, [[1500, 2500]])
        tall_clip = self.clip
        self.editor = self.make(W, H)
        self.editor.set_source_protected_ranges(self.talk, [[1500, 2500]])
        before = self.editor.project.to_dict()
        record = dict(RECORD)
        calls = {
            "sticker": lambda: self.editor.cutout_sticker(self.clip, 1000, 1500, record=record),
            "background": lambda: self.editor.new_background(self.clip, 1000, 1500, record=record),
            "make_room": lambda: self.editor.make_room(self.clip, 1000, 1500),
            "split": lambda: self.editor.split_layout(self.clip, 1000, 1500, other=self.picture),
            "focus_box": lambda: self.editor.focus_box(self.clip, 1000, 1500),
            "band": lambda: tall.band_layout(tall_clip),
        }
        for name, call in calls.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, "protected part"):
                    call()
        self.assertEqual(self.editor.project.to_dict(), before)
        with self.assertRaisesRegex(ValueError, "Arabic quotation"):
            self.editor.focus_box(self.clip, 3000, 900, text=QUOTATION)
        with self.assertRaisesRegex(ValueError, "inside the clip"):
            self.editor.make_room(self.clip, 3000, 2000)

    def test_registered_with_a_knowledge_card(self):
        import brain_knowledge
        cards = brain_knowledge.cards()
        for command in ("layout.cutout_sticker", "layout.new_background", "layout.make_room", "layout.split",
                        "layout.focus_box", "layout.band"):
            with self.subTest(command):
                spec = command_layer.get(command)
                self.assertTrue(spec.description and spec.use_when)
                self.assertIn(command, cards)
                self.assertIn("protected part", str(cards[command].notes.get("limits", "")))
                self.assertIn("recitation", str(cards[command].notes.get("not_when", "")) + cards[command].family)


if __name__ == "__main__":
    unittest.main()
